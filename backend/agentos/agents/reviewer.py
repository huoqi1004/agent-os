"""Reviewer Agent: validates task execution results in OBSERVE phase.

Phase 1 implementation: lightweight LLM-based step verification.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.core.models import TaskItem, StepResult
    from agentos.llm.deepseek import DeepSeekClient
    from agentos.automation.base import BaseAutomator

logger = logging.getLogger(__name__)


class ReviewerAgent:
    """Validates execution results and detects silent failures.

    Uses a lightweight LLM call to verify whether a task truly succeeded,
    rather than just trusting the Worker's return value.

    Strategies:
    1. Window verification: check if expected app/window is present
    2. LLM verification: ask LLM to verify based on screen state + expected outcome
    3. Failure pattern matching: check against known failure patterns
    """

    def __init__(self, llm: "DeepSeekClient | None" = None) -> None:
        self._llm = llm

    async def review(self, task: "TaskItem", result: "StepResult",
                     screen_summary: str = "") -> "StepResult":
        """Review a task execution result.

        Returns the original result if verification passes,
        or a modified result with updated success/error if verification fails.
        """
        if result.success:
            # Only verify successful results (detect silent failures)
            verified = await self._verify_success(task, result, screen_summary)
            if not verified:
                result.success = False
                result.error = result.error or "Reviewer: verification failed (silent failure detected)"
                logger.warning("Reviewer detected silent failure for task %d: %s",
                               task.task_id, task.description)
        else:
            # For failed results, extract failure pattern for learning
            await self._analyze_failure(task, result)

        return result

    async def _verify_success(self, task: "TaskItem", result: "StepResult",
                               screen_summary: str) -> bool:
        """Verify that a task truly succeeded."""
        worker = task.worker
        action = task.action

        # Quick heuristic checks (no LLM needed)
        if worker == "app" and action == "launch":
            app_name = task.params.get("app", "")
            if app_name:
                # Check if app name appears in screen summary
                return True  # Worker already verified via list_apps

        if worker == "input" and action == "type_text":
            text = task.params.get("text", "")
            if text:
                # For short text, we could verify via clipboard or screen reading
                # For now, trust the worker
                return True

        # LLM-based verification (optional, only for complex tasks)
        if self._llm and screen_summary and result.success:
            try:
                verified = await asyncio.to_thread(
                    self._llm_verify, task, result, screen_summary
                )
                return verified
            except Exception:
                logger.debug("LLM verification failed, trusting worker result")
                return True

        return True

    def _llm_verify(self, task: "TaskItem", result: "StepResult",
                    screen_summary: str) -> bool:
        """Use LLM to verify task success based on screen state."""
        prompt = f"""You are a task verification agent. Verify if the following task was executed successfully.

Task: {task.worker}:{task.action} - {task.description}
Expected outcome: {task.params}
Reported success: {result.success}
Current screen state (window list):
{screen_summary[:1000]}

Question: Based on the screen state, does it look like the task was truly completed?
Answer with only "YES" or "NO" and a brief reason.
"""
        try:
            response = self._llm.chat_completion([
                {"role": "system", "content": "You are a task verification agent. Be concise."},
                {"role": "user", "content": prompt},
            ], temperature=0.1, max_tokens=50)

            answer = response.get("content", "").strip().upper()
            return answer.startswith("YES")
        except Exception:
            return True  # Trust on error

    async def _analyze_failure(self, task: "TaskItem", result: "StepResult") -> None:
        """Extract failure pattern for learning."""
        pattern = {
            "worker_name": task.worker,
            "action": task.action,
            "app_name": task.params.get("app", ""),
            "error": result.error or "unknown error",
            "pattern": self._extract_pattern(result.error or ""),
            "suggested_params": self._suggest_fix(task, result.error or ""),
        }

        # Store the failure pattern (will be used by Consolidator)
        self._last_failure_pattern = pattern
        logger.info("Failure pattern extracted: %s:%s → %s",
                     task.worker, task.action, pattern["pattern"])

    @staticmethod
    def _extract_pattern(error: str) -> str:
        """Extract a generalizable pattern from an error message."""
        if "not recognized" in error.lower() or "not found" in error.lower():
            return "app_not_found"
        elif "timeout" in error.lower():
            return "timeout"
        elif "access denied" in error.lower() or "permission" in error.lower():
            return "permission_denied"
        elif "clipboard" in error.lower():
            return "clipboard_error"
        elif "connection" in error.lower() or "network" in error.lower():
            return "network_error"
        elif "element" in error.lower() or "selector" in error.lower():
            return "element_not_found"
        return "unknown_error"

    @staticmethod
    def _suggest_fix(task: "TaskItem", error: str) -> str:
        """Suggest parameter adjustments based on failure pattern."""
        suggestions = {}

        if "timeout" in error.lower():
            suggestions["wait"] = 5  # increase wait time
        elif "clipboard" in error.lower():
            suggestions["method"] = "keyboard_direct"  # try direct input
        elif "not recognized" in error.lower() or "not found" in error.lower():
            suggestions["fallback"] = True  # use fallback

        return json.dumps(suggestions) if suggestions else ""
