"""Orchestrator: Hermes-style Agent Loop for task execution."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from agentos.core.models import (
    TaskPlan, TaskStatus, StepStatus, StepResult, TaskItem, WSMessage,
)
from agentos.core.state_machine import StateMachine
from agentos.config import CONFIG

if TYPE_CHECKING:
    from agentos.runtime import AgentOSRuntime

logger = logging.getLogger(__name__)


class TaskOrchestrator:
    """Hermes-style Agent Loop orchestrator.
    
    Manages the full execution lifecycle:
    PERCEIVE → BUILD → THINK → ACT → OBSERVE → CONSOLIDATE
    """

    def __init__(self, runtime: "AgentOSRuntime") -> None:
        self._rt = runtime
        self._state_machine = StateMachine(TaskStatus.IDLE)
        self._current_plan: TaskPlan | None = None
        self._steer_buffer: str = ""  # for /steer mid-execution
        self._cancelled = False
        self._pending_confirmation: bool | None = None

    @property
    def state(self) -> TaskStatus:
        return self._state_machine.current

    @property
    def current_plan(self) -> TaskPlan | None:
        return self._current_plan

    async def run(self, user_command: str) -> dict[str, Any]:
        """Main entry point: run a full task from command to completion."""
        self._cancelled = False
        self._state_machine.reset()
        import uuid as _uuid
        import json as _json
        task_state_id = _uuid.uuid4().hex[:12]

        try:
            # Phase 1: PERCEIVE
            await self._transition(TaskStatus.PLANNING)
            screen_summary = await asyncio.to_thread(self._rt.perception.get_screen_summary)

            # Phase 2: BUILD (retrieve memory)
            memory_context = await self._rt.memory.retrieve(user_command)

            # Phase 3: THINK (Supervisor generates plan)
            plan = await self._rt.supervisor.plan(user_command, screen_summary, memory_context)

            if plan.needs_clarification:
                await self._push_ws(WSMessage(
                    type="clarification_request",
                    data={"question": plan.clarification_question},
                ))
                return {"status": "needs_clarification", "question": plan.clarification_question}

            self._current_plan = plan

            # Push task plan to frontend so it can render step cards
            await self._push_ws(WSMessage(
                type="task_plan",
                data={
                    "intent": plan.intent,
                    "reasoning": plan.reasoning,
                    "confidence": plan.confidence,
                    "tasks": [
                        {
                            "task_id": t.task_id,
                            "worker": t.worker,
                            "action": t.action,
                            "params": t.params,
                            "description": t.description,
                        }
                        for t in plan.tasks
                    ],
                },
            ))

            # Phase 4: ACT (execute each task)
            await self._transition(TaskStatus.EXECUTING)
            total_steps = len(plan.tasks)

            # Check if any tasks have DAG dependencies
            has_dag = any(
                t.params.get("depends_on") for t in plan.tasks if t.params
            )

            if has_dag:
                # Use DAG executor for parallel task execution
                from agentos.orchestrator.dag import DAGExecutor
                dag = DAGExecutor(self)
                results = await dag.execute(plan)

                # Count successes
                completed_steps = sum(1 for r in results if r and r.success)
            else:
                # Linear execution (original path)
                for i, task in enumerate(plan.tasks):
                    if self._cancelled:
                        await self._transition(TaskStatus.CANCELLED)
                        return {"status": "cancelled", "steps_completed": i}

                    # Wait if paused
                    while self._state_machine.current == TaskStatus.PAUSED and not self._cancelled:
                        await asyncio.sleep(0.2)

                    if self._cancelled:
                        await self._transition(TaskStatus.CANCELLED)
                        return {"status": "cancelled", "steps_completed": i}

                    # Execute step
                    task.status = StepStatus.RUNNING
                    task.started_at = time.time()

                    # Notify frontend that this step is now running
                    await self._push_ws(WSMessage(
                        type="step_update",
                        task_id=str(task.task_id),
                        data={
                            "task_id": task.task_id,
                            "description": task.description,
                            "worker": task.worker,
                            "action": task.action,
                        },
                    ))

                    result = await self._execute_task(task)

                    # Persist state for crash recovery
                    self._rt.memory.store.save_task_state(
                        task_state_id, user_command, "executing",
                        _json.dumps({
                            "intent": plan.intent,
                            "tasks": [{"worker": t.worker, "action": t.action,
                                       "params": t.params, "description": t.description}
                                      for t in plan.tasks]
                        }, default=str),
                        i + 1, total_steps,
                    )

                    task.result = result
                    task.completed_at = time.time()
                    task.duration_ms = int((task.completed_at - task.started_at) * 1000)

                    # Phase 5: OBSERVE
                    await self._observe_step(task, result)

                    # Push step update to frontend
                    await self._push_ws(WSMessage(
                        type="step_complete",
                        task_id=str(task.task_id),
                        data={
                            "task_id": task.task_id,
                            "status": result.success,
                            "description": result.description,
                            "duration_ms": task.duration_ms,
                            "error": result.error,
                        },
                    ))

            # Phase 6: CONSOLIDATE
            await self._rt.memory.consolidate()
            await self._transition(TaskStatus.COMPLETED)
            # Clean up persisted state
            self._rt.memory.store.delete_task_state(task_state_id)

            return {
                "status": "completed",
                "total_steps": total_steps,
                "completed_steps": len([t for t in plan.tasks if t.result and t.result.success]),
                "plan": plan,
            }

        except Exception as e:
            logger.exception("Orchestrator run failed")
            await self._transition(TaskStatus.ERROR)
            return {"status": "error", "error": str(e)}

    async def cancel(self) -> None:
        """Cancel the current task."""
        self._cancelled = True

    async def pause(self) -> None:
        self._state_machine.transition(TaskStatus.PAUSED)
        await self._push_ws(WSMessage(type="state_change", data={"new_state": "paused"}))

    async def resume(self) -> None:
        self._state_machine.transition(TaskStatus.EXECUTING)
        await self._push_ws(WSMessage(type="state_change", data={"new_state": "executing"}))

    async def steer(self, instruction: str) -> None:
        """Inject mid-execution guidance (/steer)."""
        self._steer_buffer = instruction
        logger.info("Steer instruction received: %s", instruction[:100])

    async def _execute_task(self, task: TaskItem) -> StepResult:
        """Dispatch task to the appropriate Worker.
        
        Security: Runs pre_tool_call hooks (can veto/require confirmation)
        and post_tool_call hooks (audit logging) via PluginManager.
        """
        worker_name = task.worker
        worker = self._rt.workers.get(worker_name)

        if not worker:
            return StepResult(
                task_id=task.task_id, success=False,
                error=f"Unknown worker: {worker_name}",
            )

        # ── Phase: pre_tool_call hooks (security audit, confirmation) ──
        hook_context = {
            "task": task,
            "worker": worker_name,
            "action": task.action,
            "params": task.params,
        }
        pre_result = await self._rt.plugin_manager.run_hooks("pre_tool_call", hook_context)

        if pre_result.veto:
            # Hook blocked execution
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description,
                error=f"Blocked by {pre_result.message or 'security policy'}",
            )

        if pre_result.require_confirmation and CONFIG.automation.enable_confirmations:
            # Push confirmation request to frontend and wait
            confirmed = await self._request_confirmation(task, pre_result.message)
            if not confirmed:
                return StepResult(
                    task_id=task.task_id, success=False,
                    description=task.description,
                    error="User denied confirmation",
                )

        # ── Execute the task ──
        try:
            result = await worker.execute(task, self._rt.automator, self._rt.input_engine)

            # ── Phase: post_tool_call hooks (audit, transform) ──
            post_context = {
                "task": task,
                "worker": worker_name,
                "action": task.action,
                "params": task.params,
                "result": result,
            }
            post_hook = await self._rt.plugin_manager.run_hooks("post_tool_call", post_context)
            if post_hook.transformed_result is not None:
                result = post_hook.transformed_result

            return result
        except Exception as e:
            logger.exception("Worker %s failed on task %d", worker_name, task.task_id)
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    async def _request_confirmation(self, task: TaskItem, reason: str) -> bool:
        """Push confirmation dialog to frontend and wait for response."""
        import asyncio

        # Push confirmation request
        await self._push_ws(WSMessage(
            type="confirm_request",
            task_id=str(task.task_id),
            data={
                "task_id": task.task_id,
                "description": task.description,
                "reason": reason,
                "worker": task.worker,
                "action": task.action,
                "params": task.params,
            },
        ))

        # Wait for confirmation (30 second timeout → auto-deny)
        self._pending_confirmation = None
        try:
            await asyncio.wait_for(
                self._wait_for_confirmation(task.task_id),
                timeout=30.0,
            )
        except asyncio.TimeoutError:
            logger.warning("Confirmation timeout for task %d", task.task_id)
            return False

        return self._pending_confirmation or False

    async def _wait_for_confirmation(self, task_id: int) -> None:
        """Wait until confirmation is received."""
        while self._pending_confirmation is None:
            await asyncio.sleep(0.3)

    def respond_confirmation(self, task_id: int, confirmed: bool) -> None:
        """Called by WebSocket handler when user responds to confirmation."""
        self._pending_confirmation = confirmed

    async def _observe_step(self, task: TaskItem, result: StepResult) -> None:
        """Record step result to memory, run reviewer, and push TTS feedback."""
        # ── Reviewer: verify the result (detect silent failures) ──
        if self._rt.reviewer:
            screen_summary = await asyncio.to_thread(
                self._rt.perception.get_screen_summary
            )
            result = await self._rt.reviewer.review(task, result, screen_summary)

        # ── Record to episodic memory ──
        await self._rt.memory.record_episode(
            user_command=self._current_plan.user_command if self._current_plan else "",
            task_id=task.task_id,
            worker_name=task.worker,
            action=task.action,
            params=task.params,
            result={"success": result.success, "error": result.error},
            success=result.success,
            duration_ms=task.duration_ms,
        )

        # ── Learn from failure (Phase 1: failure mode learning) ──
        if not result.success and self._rt.reviewer:
            failure_pattern = getattr(self._rt.reviewer, "_last_failure_pattern", None)
            if failure_pattern:
                import uuid as _uuid
                failure_pattern["id"] = _uuid.uuid4().hex[:12]
                self._rt.memory.store.insert_failure_pattern(failure_pattern)
                logger.info("Stored failure pattern: %s", failure_pattern.get("pattern", ""))

        # TTS feedback
        if result.success and not CONFIG.voice.silent_mode:
            desc = result.description or task.description
            if desc:
                await self._rt.tts_speak(desc[:80])

    async def _transition(self, state: TaskStatus) -> None:
        if not self._state_machine.transition(state):
            logger.warning("Transition to %s failed; current state: %s",
                           state.value, self._state_machine.current.value)
            return
        await self._push_ws(WSMessage(type="state_change", data={"new_state": state.value}))

    async def _push_ws(self, msg: WSMessage) -> None:
        if self._rt.server_bridge:
            await self._rt.server_bridge.push(msg)
