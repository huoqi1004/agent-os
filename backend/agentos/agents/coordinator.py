"""Multi-Agent Coordinator: orchestrates Planner / Executor / Reviewer.

Phase 3 (v1.0): Central coordinator that manages the multi-agent workflow:

    User Command
         │
    ┌────▼────┐
    │Coordinator│
    └──┬──┬──┬─┘
       │  │  │
  ┌────┘  │  └────┐
  ▼       ▼       ▼
Planner  Executor  Reviewer

Key features:
- Agents communicate via typed messages
- Reviewer can trigger re-planning via Coordinator
- Agent activity pushed to frontend in real-time
- Retry with modified params (max 2 retries per step)
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from agentos.agents.base import (
    BaseAgent, AgentRole, AgentState, AgentMessage, AgentActivity,
)
from agentos.agents.planner import PlannerAgent
from agentos.agents.executor import ExecutorAgent
from agentos.agents.reviewer import ReviewerAgent
from agentos.core.models import (
    TaskPlan, TaskStatus, StepStatus, StepResult, TaskItem, WSMessage,
)

if TYPE_CHECKING:
    from agentos.runtime import AgentOSRuntime

logger = logging.getLogger(__name__)

MAX_RETRIES = 2  # max replan attempts per task failure


class MultiAgentCoordinator:
    """Coordinates the Planner → Executor → Reviewer pipeline.

    Workflow:
    1. PERCEIVE: get screen state
    2. BUILD: retrieve memory
    3. PLAN: PlannerAgent generates TaskPlan
    4. For each task:
       a. EXECUTE: ExecutorAgent runs the task
       b. REVIEW: ReviewerAgent verifies the result
       c. If failed and retries remain → re-plan and retry
    5. CONSOLIDATE: store memory
    """

    role = AgentRole.COORDINATOR

    def __init__(self, runtime: "AgentOSRuntime") -> None:
        self._rt = runtime
        self.planner = PlannerAgent(runtime.llm)
        self.executor = ExecutorAgent(runtime)
        self.reviewer = runtime.reviewer  # reuse existing ReviewerAgent

        self._message_bus: list[AgentMessage] = []
        self._current_plan: TaskPlan | None = None
        self._retry_count: int = 0
        self._cancelled = False
        self._paused = False
        self._pending_confirmation: bool | None = None

        # Observability hook: set by Tracer if enabled
        self._on_activity = None  # callable(AgentActivity) -> None

    @property
    def agents(self) -> dict[str, BaseAgent]:
        return {
            "planner": self.planner,
            "executor": self.executor,
            "reviewer": self.reviewer,
        }

    @property
    def current_plan(self) -> TaskPlan | None:
        return self._current_plan

    def _send(self, msg: AgentMessage) -> None:
        """Send a message on the bus and log it."""
        self._message_bus.append(msg)
        logger.debug("AgentMsg %s → %s: %s", msg.from_role.value, msg.to_role.value, msg.msg_type)

    def _emit_activity(self, activity: AgentActivity) -> None:
        """Emit an activity event for observability."""
        if self._on_activity:
            try:
                self._on_activity(activity)
            except Exception:
                logger.debug("Activity callback failed", exc_info=True)

    async def run(self, user_command: str) -> dict[str, Any]:
        """Main entry: coordinate the full agent pipeline."""
        self._cancelled = False
        self._retry_count = 0
        self._message_bus.clear()

        import uuid as _uuid
        import json as _json
        task_state_id = _uuid.uuid4().hex[:12]

        try:
            # ── Phase 1: PERCEIVE ──
            activity = self.planner.set_state(AgentState.THINKING, "perceive", "getting screen state")
            self._emit_activity(activity)

            screen_summary = await asyncio.to_thread(
                self._rt.perception.get_screen_summary
            )

            # ── Phase 2: BUILD (memory + knowledge) ──
            memory_context = await self._rt.memory.retrieve(user_command)

            # Pre-search the knowledge base for relevant context
            knowledge_context = ""
            try:
                kw_worker = self._rt.workers.get("knowledge")
                if kw_worker:
                    from agentos.core.models import TaskItem
                    kw_task = TaskItem(
                        task_id=0, worker="knowledge", action="search",
                        params={"query": user_command, "top_k": 3},
                        description="KB pre-search",
                    )
                    kw_result = await kw_worker.execute(kw_task, None, None)
                    if kw_result.success and kw_result.data.get("count", 0) > 0:
                        results = kw_result.data.get("results", [])
                        kb_lines = []
                        for r in results:
                            preview = r.get("content", "")[:300]
                            kb_lines.append(
                                f"  - [{r.get('title', '')}] {preview}"
                            )
                        knowledge_context = (
                            "\n\nKnowledge Context (from KB):\n"
                            + "\n".join(kb_lines)
                        )
                        logger.info("KB pre-search: %d results injected",
                                   kw_result.data.get("count", 0))
            except Exception as e:
                logger.debug("KB pre-search failed: %s", e)

            # ── Phase 3: PLAN ──
            self._send(AgentMessage(
                from_role=AgentRole.COORDINATOR,
                to_role=AgentRole.PLANNER,
                msg_type="plan_request",
                content={"command": user_command},
            ))

            plan = await self.planner.plan(
                user_command, screen_summary,
                memory_context + knowledge_context,
            )

            # ── Direct Reply: skip all workers and show text directly ──
            if plan.direct_reply:
                await self._push_ws(WSMessage(
                    type="task_plan",
                    data={
                        "intent": plan.intent or "直接回复",
                        "reasoning": plan.reasoning or "",
                        "confidence": plan.confidence,
                        "tasks": [],
                    },
                ))
                # Send the direct reply as a text message
                await self._push_ws(WSMessage(
                    type="step_complete",
                    task_id="direct",
                    data={
                        "task_id": "direct",
                        "status": True,
                        "description": "直接回复",
                        "result_text": plan.direct_reply,
                        "result_data": {"text": plan.direct_reply},
                    },
                ))
                # Send task_complete
                await self._push_ws(WSMessage(
                    type="task_complete",
                    data={
                        "status": "completed",
                        "total_steps": 1,
                        "completed_steps": 1,
                        "summary": plan.direct_reply[:200],
                        "steps": [{
                            "task_id": "direct",
                            "description": "直接回复",
                            "success": True,
                            "text": plan.direct_reply,
                        }],
                    },
                ))
                await self._push_state(TaskStatus.COMPLETED)
                # Save to conversation history
                self._conversation_history.append(
                    {"role": "user", "content": user_command}
                )
                self._conversation_history.append(
                    {"role": "assistant", "content": plan.direct_reply}
                )
                return {"status": "completed", "reply": plan.direct_reply}

            if plan.needs_clarification:
                # Also send task_complete so the frontend shows a completion card
                await self._push_ws(WSMessage(
                    type="task_complete",
                    data={
                        "status": "needs_clarification",
                        "total_steps": 0,
                        "completed_steps": 0,
                        "summary": plan.clarification_question or "需要更多信息，请补充描述。",
                        "question": plan.clarification_question,
                    },
                ))
                await self._push_ws(WSMessage(
                    type="clarification_request",
                    data={"question": plan.clarification_question},
                ))
                await self._push_state(TaskStatus.COMPLETED)
                return {"status": "needs_clarification", "question": plan.clarification_question}

            self._current_plan = plan
            self._send(AgentMessage(
                from_role=AgentRole.PLANNER,
                to_role=AgentRole.COORDINATOR,
                msg_type="plan_result",
                content={"task_count": len(plan.tasks), "confidence": plan.confidence},
            ))

            # Push plan to frontend
            await self._push_ws(WSMessage(
                type="task_plan",
                data={
                    "intent": plan.intent,
                    "reasoning": plan.reasoning,
                    "confidence": plan.confidence,
                    "agent": "multi_agent_coordinator",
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

            # ── Phase 4: EXECUTE ──
            total_steps = len(plan.tasks)

            # Check for DAG dependencies
            has_dag = any(
                t.params.get("depends_on") for t in plan.tasks if t.params
            )

            if has_dag:
                from agentos.orchestrator.dag import DAGExecutor
                # DAG executor uses coordinator's execute method
                dag = _CoordinatorDAGAdapter(self)
                results = await dag.execute(plan)
                completed_steps = sum(1 for r in results if r and r.success)
            else:
                completed_steps = 0
                for i, task in enumerate(plan.tasks):
                    if self._cancelled:
                        await self._push_state(TaskStatus.CANCELLED)
                        return {"status": "cancelled", "steps_completed": i}

                    while self._paused and not self._cancelled:
                        await asyncio.sleep(0.2)
                    if self._cancelled:
                        await self._push_state(TaskStatus.CANCELLED)
                        return {"status": "cancelled", "steps_completed": i}

                    task.status = StepStatus.RUNNING
                    task.started_at = time.time()

                    await self._push_ws(WSMessage(
                        type="step_update",
                        task_id=str(task.task_id),
                        data={
                            "task_id": task.task_id,
                            "description": task.description,
                            "worker": task.worker,
                            "action": task.action,
                            "agent": "executor",
                        },
                    ))

                    result = await self._execute_with_review(task, user_command, screen_summary)

                    # Persist state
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

                    # Push step result
                    await self._push_ws(WSMessage(
                        type="step_complete",
                        task_id=str(task.task_id),
                        data={
                            "task_id": task.task_id,
                            "status": result.success,
                            "description": result.description,
                            "duration_ms": task.duration_ms,
                            "error": result.error,
                            "reviewed": True,
                            "result_data": result.data if result.data else {},
                            "result_text": result.data.get("text", "") if result.data else "",
                        },
                    ))

                    if result.success:
                        completed_steps += 1

            # ── Phase 5: CONSOLIDATE ──
            # Build a summary of step results for the frontend
            step_summaries: list[dict] = []
            for task in plan.tasks:
                if task.result:
                    step_summaries.append({
                        "task_id": task.task_id,
                        "description": task.description,
                        "worker": task.worker,
                        "action": task.action,
                        "success": task.result.success,
                        "error": task.result.error,
                        "data": task.result.data if task.result.data else {},
                        "text": task.result.data.get("text", "") if task.result.data else "",
                    })

            # Send task_complete BEFORE consolidate so frontend gets immediate feedback
            await self._push_ws(WSMessage(
                type="task_complete",
                data={
                    "status": "completed",
                    "total_steps": total_steps,
                    "completed_steps": completed_steps,
                    "agent_stats": self._get_agent_stats(),
                    "steps": step_summaries,
                    "summary": f"任务完成，{completed_steps}/{total_steps} 步成功执行。",
                },
            ))

            # Run memory consolidation in background (non-blocking)
            try:
                await asyncio.wait_for(self._rt.memory.consolidate(), timeout=10.0)
            except asyncio.TimeoutError:
                logger.warning("Memory consolidation timed out, skipping")
            except Exception:
                logger.warning("Memory consolidation failed", exc_info=True)

            await self._push_state(TaskStatus.COMPLETED)
            self._rt.memory.store.delete_task_state(task_state_id)

            return {
                "status": "completed",
                "total_steps": total_steps,
                "completed_steps": completed_steps,
                "plan": plan,
                "agent_stats": self._get_agent_stats(),
            }

        except Exception as e:
            logger.exception("Coordinator run failed")
            await self._push_state(TaskStatus.ERROR)
            return {"status": "error", "error": str(e)}

    async def _execute_with_review(self, task: TaskItem, user_command: str,
                                    screen_summary: str) -> StepResult:
        """Execute a task and have the Reviewer verify it.

        If Reviewer detects failure and retries remain, re-plan and retry.
        """
        # Ensure timing fields are set
        if not task.started_at:
            task.started_at = time.time()

        # Execute
        self._send(AgentMessage(
            from_role=AgentRole.COORDINATOR,
            to_role=AgentRole.EXECUTOR,
            msg_type="execute_task",
            content={"task_id": task.task_id, "worker": task.worker, "action": task.action},
        ))

        result = await self.executor.execute(task)

        # Set completion timing
        task.completed_at = time.time()
        task.result = result
        duration_ms = int((task.completed_at - task.started_at) * 1000)

        # Review
        self._send(AgentMessage(
            from_role=AgentRole.COORDINATOR,
            to_role=AgentRole.REVIEWER,
            msg_type="review_request",
            content={"task_id": task.task_id, "success": result.success},
        ))

        if self.reviewer:
            fresh_screen = await asyncio.to_thread(
                self._rt.perception.get_screen_summary
            )
            result = await self.reviewer.review(task, result, fresh_screen)
            self._emit_activity(AgentActivity(
                agent=AgentRole.REVIEWER,
                state=AgentState.DONE,
                action="reviewed",
                detail=f"task {task.task_id}: {'pass' if result.success else 'fail'}",
            ))

        # Record to memory
        await self._rt.memory.record_episode(
            user_command=self._current_plan.user_command if self._current_plan else "",
            task_id=task.task_id,
            worker_name=task.worker,
            action=task.action,
            params=task.params,
            result={"success": result.success, "error": result.error},
            success=result.success,
            duration_ms=duration_ms,
        )

        # Failure learning
        if not result.success and self.reviewer:
            failure_pattern = getattr(self.reviewer, "_last_failure_pattern", None)
            if failure_pattern:
                import uuid as _uuid
                failure_pattern["id"] = _uuid.uuid4().hex[:12]
                self._rt.memory.store.insert_failure_pattern(failure_pattern)
                logger.info("Stored failure pattern: %s", failure_pattern.get("pattern", ""))

        # Retry logic
        if not result.success and self._retry_count < MAX_RETRIES:
            self._retry_count += 1
            logger.info("Coordinator: retry %d/%d for task %d (reason: %s)",
                        self._retry_count, MAX_RETRIES, task.task_id, result.error[:80])

            self._send(AgentMessage(
                from_role=AgentRole.REVIEWER,
                to_role=AgentRole.COORDINATOR,
                msg_type="replan_request",
                content={"task_id": task.task_id, "reason": result.error},
            ))

            # Re-plan with failure context
            try:
                replanned = await self.planner.replan(
                    user_command, task.task_id, result.error or "unknown",
                    screen_summary,
                )
                if replanned.tasks:
                    # Execute the first task of the replan (the alternative approach)
                    retry_task = replanned.tasks[0]
                    retry_task.task_id = task.task_id  # preserve original ID
                    retry_task.started_at = time.time()
                    self._send(AgentMessage(
                        from_role=AgentRole.COORDINATOR,
                        to_role=AgentRole.EXECUTOR,
                        msg_type="retry_execute",
                        content={"task_id": retry_task.task_id, "attempt": self._retry_count},
                    ))
                    retry_result = await self.executor.execute(retry_task)
                    retry_task.completed_at = time.time()
                    if retry_result.success:
                        return retry_result
            except Exception:
                logger.warning("Replan failed, keeping original result", exc_info=True)

        # TTS feedback
        if result.success and self._rt.tts is not None:
            from agentos.config import CONFIG
            if not CONFIG.voice.silent_mode:
                desc = result.description or task.description
                if desc:
                    await self._rt.tts_speak(desc[:80])

        return result

    def _get_agent_stats(self) -> dict:
        return {
            "planner": {"plans": self.planner.plan_count},
            "executor": self.executor.stats,
            "messages": len(self._message_bus),
            "retries": self._retry_count,
        }

    async def cancel(self) -> None:
        self._cancelled = True
        for agent in self.agents.values():
            if hasattr(agent, 'set_state'):
                agent.set_state(AgentState.IDLE, "cancelled")

    async def pause(self) -> None:
        self._paused = True
        await self._push_state(TaskStatus.PAUSED)

    async def resume(self) -> None:
        self._paused = False
        await self._push_state(TaskStatus.EXECUTING)

    async def steer(self, instruction: str) -> None:
        self._send(AgentMessage(
            from_role=AgentRole.COORDINATOR,
            to_role=AgentRole.PLANNER,
            msg_type="steer",
            content={"instruction": instruction},
        ))
        logger.info("Steer instruction: %s", instruction[:100])

    def respond_confirmation(self, task_id: int, confirmed: bool) -> None:
        """Called by WebSocket handler when user responds to confirmation."""
        self._pending_confirmation = confirmed
        # Also forward to orchestrator for backward compatibility
        if hasattr(self._rt, 'orchestrator'):
            self._rt.orchestrator.respond_confirmation(task_id, confirmed)

    async def _request_confirmation(self, task: TaskItem, reason: str) -> bool:
        """Push confirmation dialog to frontend and wait for response.

        Sends a single confirm_request message and waits for the user
        to respond via the WebSocket confirm_response message.
        """
        import asyncio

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

    async def _push_state(self, state: TaskStatus) -> None:
        await self._push_ws(WSMessage(type="state_change", data={"new_state": state.value}))

    async def _push_ws(self, msg: WSMessage) -> None:
        if self._rt.server_bridge:
            await self._rt.server_bridge.push(msg)


class _CoordinatorDAGAdapter:
    """Adapter that lets DAGExecutor use the Coordinator's execute method."""

    def __init__(self, coordinator: MultiAgentCoordinator) -> None:
        self._coord = coordinator

    async def execute(self, plan: TaskPlan) -> list[StepResult]:
        from agentos.orchestrator.dag import DAGExecutor
        # Create a temporary orchestrator-like object for DAGExecutor
        class _ProxyOrchestrator:
            def __init__(self, coord):
                self._coord = coord
                self._rt = coord._rt

            async def _execute_task(self, task: TaskItem) -> StepResult:
                if not task.started_at:
                    task.started_at = time.time()
                result = await self._coord.executor.execute(task)
                task.completed_at = time.time()
                task.result = result
                return result

            async def _observe_step(self, task: TaskItem, result: StepResult) -> None:
                if self._coord.reviewer:
                    screen = await asyncio.to_thread(
                        self._coord._rt.perception.get_screen_summary
                    )
                    result = await self._coord.reviewer.review(task, result, screen)
                duration_ms = int((task.completed_at - task.started_at) * 1000) if task.started_at and task.completed_at else 0
                await self._coord._rt.memory.record_episode(
                    user_command=plan.user_command,
                    task_id=task.task_id,
                    worker_name=task.worker,
                    action=task.action,
                    params=task.params,
                    result={"success": result.success, "error": result.error},
                    success=result.success,
                    duration_ms=duration_ms,
                )

        proxy = _ProxyOrchestrator(self._coord)
        dag = DAGExecutor(proxy)
        return await dag.execute(plan)
