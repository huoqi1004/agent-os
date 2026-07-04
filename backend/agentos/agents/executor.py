"""Executor Agent: executes individual tasks via Workers.

Phase 3 (v1.0): Wraps the orchestrator's task execution logic with agent
lifecycle management. Handles pre/post hooks, confirmation flow, and
reports results back to the Coordinator.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import TYPE_CHECKING, Any

from agentos.agents.base import BaseAgent, AgentRole, AgentState
from agentos.config import CONFIG
from agentos.core.models import StepResult, TaskItem, WSMessage

if TYPE_CHECKING:
    from agentos.runtime import AgentOSRuntime

logger = logging.getLogger(__name__)

# Template variable pattern: {{task N.result}}, {{task N.result.text}}, {{task N.data.field}}
_TEMPLATE_RE = re.compile(r"\{\{task\s*(\d+)\.result(?:\.(\w+))?\}\}", re.IGNORECASE)
# Also support {{result}}, {{prev_result}}
_PREV_RE = re.compile(r"\{\{(?:prev_result|result)\}\}", re.IGNORECASE)


class ExecutorAgent(BaseAgent):
    """Executes tasks by dispatching to the appropriate Worker.

    Responsibilities:
    1. Receive TaskItem from Coordinator
    2. Interpolate template variables in params (e.g. {{task 1.result}})
    3. Run pre_tool_call hooks (security audit, confirmation)
    4. Dispatch to the correct Worker
    5. Run post_tool_call hooks (audit, transform)
    6. Report StepResult back to Coordinator
    """

    role = AgentRole.EXECUTOR

    def __init__(self, runtime: "AgentOSRuntime | None" = None) -> None:
        super().__init__("Executor")
        self._rt = runtime
        self._exec_count = 0
        self._success_count = 0
        # Store results by task_id for template interpolation
        self._task_results: dict[int, StepResult] = {}

    def store_result(self, task_id: int, result: StepResult) -> None:
        """Store a completed task's result for later template interpolation."""
        self._task_results[task_id] = result

    def _interpolate_params(self, params: dict) -> dict:
        """Replace template variables in params with actual results from prior tasks.

        Supports:
        - {{task 1.result}} → result.data.text or result.description
        - {{task 1.result.text}} → result.data["text"]
        - {{task 1.result.snippet}} → result.data["snippet"]
        - {{prev_result}} → last completed task's text
        """
        if not params:
            return params

        interpolated = {}
        for key, value in params.items():
            if isinstance(value, str):
                interpolated[key] = self._interpolate_string(value)
            elif isinstance(value, list):
                interpolated[key] = [
                    self._interpolate_string(v) if isinstance(v, str) else v
                    for v in value
                ]
            elif isinstance(value, dict):
                interpolated[key] = self._interpolate_params(value)
            else:
                interpolated[key] = value
        return interpolated

    def _interpolate_string(self, text: str) -> str:
        """Replace template variables in a string."""
        # Replace {{task N.result.field}} patterns
        def replace_task(match):
            task_id = int(match.group(1))
            field = match.group(2)  # optional field name
            result = self._task_results.get(task_id)
            if not result:
                return match.group(0)  # keep original if no result

            if field:
                # Try data dict first, then attributes
                if result.data and field in result.data:
                    val = result.data[field]
                    return str(val) if val is not None else ""
                return getattr(result, field, "")
            else:
                # Default: return the most useful text representation
                if result.data:
                    # Priority: text > results > summary > data string
                    text_val = result.data.get("text") or result.data.get("summary")
                    if text_val:
                        return str(text_val)
                    # For search results, format them nicely
                    results_list = result.data.get("results")
                    if results_list and isinstance(results_list, list):
                        lines = []
                        for i, r in enumerate(results_list, 1):
                            title = r.get("title", "")
                            url = r.get("url", "")
                            snippet = r.get("snippet", "")
                            lines.append(f"{i}. {title}\n   {snippet}\n   {url}")
                        return "\n\n".join(lines)
                    return str(result.data)
                return result.description or ""

        text = _TEMPLATE_RE.sub(replace_task, text)

        # Replace {{prev_result}} with last result
        if _PREV_RE.search(text) and self._task_results:
            last_id = max(self._task_results.keys())
            last_result = self._task_results[last_id]
            if last_result.data:
                prev_text = last_result.data.get("text") or last_result.data.get("summary") or str(last_result.data)
            else:
                prev_text = last_result.description or ""
            text = _PREV_RE.sub(prev_text, text)

        return text

    async def execute(self, task: TaskItem) -> StepResult:
        """Execute a single task through the Worker pipeline."""
        self.set_state(AgentState.ACTING, f"{task.worker}:{task.action}",
                       task.description[:80])

        if not self._rt:
            return StepResult(task_id=task.task_id, success=False,
                              error="Runtime not initialized")

        # ── Template variable interpolation ──
        # Replace {{task N.result}} in params with actual prior results
        original_params = task.params
        try:
            task.params = self._interpolate_params(task.params)
            if task.params != original_params:
                logger.info("Executor: interpolated params for task %d (%s)",
                           task.task_id, task.action)
        except Exception as e:
            logger.warning("Executor: param interpolation failed: %s", e)

        worker_name = task.worker
        worker = self._rt.workers.get(worker_name)

        if not worker:
            self.set_state(AgentState.ERROR, "worker_not_found", worker_name)
            return StepResult(
                task_id=task.task_id, success=False,
                error=f"Unknown worker: {worker_name}",
            )

        # ── pre_tool_call hooks ──
        hook_context = {
            "task": task,
            "worker": worker_name,
            "action": task.action,
            "params": task.params,
        }
        pre_result = await self._rt.plugin_manager.run_hooks("pre_tool_call", hook_context)

        if pre_result.veto:
            self.set_state(AgentState.ERROR, "blocked", pre_result.message or "security policy")
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description,
                error=f"Blocked by {pre_result.message or 'security policy'}",
            )

        if pre_result.require_confirmation and CONFIG.automation.enable_confirmations:
            confirmed = await self._request_confirmation(task, pre_result.message)
            if not confirmed:
                self.set_state(AgentState.ERROR, "denied", "user denied")
                return StepResult(
                    task_id=task.task_id, success=False,
                    description=task.description,
                    error="User denied confirmation",
                )

        # ── Execute via Worker ──
        try:
            result = await worker.execute(task, self._rt.automator, self._rt.input_engine)

            # Store result for template interpolation by later tasks
            self.store_result(task.task_id, result)

            # ── post_tool_call hooks ──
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

            self._exec_count += 1
            if result.success:
                self._success_count += 1
                self.set_state(AgentState.DONE, "executed", task.description[:80])
            else:
                self.set_state(AgentState.ERROR, "exec_failed", result.error[:80])

            return result

        except Exception as e:
            logger.exception("Executor: worker %s failed on task %d", worker_name, task.task_id)
            self.set_state(AgentState.ERROR, "exception", str(e)[:80])
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    async def _request_confirmation(self, task: TaskItem, reason: str) -> bool:
        """Push confirmation dialog and wait for response.

        Delegates entirely to the coordinator's confirmation mechanism
        to avoid duplicate confirm_request messages.
        """
        if hasattr(self._rt, 'coordinator'):
            return await self._rt.coordinator._request_confirmation(task, reason)
        elif hasattr(self._rt, 'orchestrator'):
            return await self._rt.orchestrator._request_confirmation(task, reason)
        return False

    @property
    def stats(self) -> dict:
        return {
            "total_executed": self._exec_count,
            "successful": self._success_count,
            "failed": self._exec_count - self._success_count,
        }
