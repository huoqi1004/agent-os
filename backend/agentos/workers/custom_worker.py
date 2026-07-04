"""Custom Worker — delegates to user-defined sub-agents.

This worker handles the "custom" worker type, which allows the main
agent pipeline to delegate tasks to user-defined custom sub-agents.
"""

from __future__ import annotations

import logging
from typing import Any

from agentos.workers.base import BaseWorker
from agentos.core.models import StepResult, TaskItem

logger = logging.getLogger(__name__)


class CustomWorker(BaseWorker):
    """Worker that delegates to custom sub-agents."""

    name = "custom"
    capabilities = ["delegate"]

    def __init__(self) -> None:
        self._runtime = None

    def set_runtime(self, runtime: Any) -> None:
        """Inject the runtime reference for accessing custom_agent_manager."""
        self._runtime = runtime

    async def execute(self, task: TaskItem, automator: Any, input_engine: Any) -> StepResult:
        """Delegate execution to a custom sub-agent."""
        if not self._runtime or not hasattr(self._runtime, "custom_agent_manager"):
            return StepResult(
                task_id=task.task_id,
                success=False,
                error="Custom agent manager not available",
                data={},
            )

        agent_id = task.params.get("agent_id", "")
        user_input = task.params.get("input", "")

        if not agent_id:
            return StepResult(
                task_id=task.task_id,
                success=False,
                error="Missing agent_id in params",
                data={},
            )

        try:
            result = await self._runtime.custom_agent_manager.execute(
                agent_id, user_input, self._runtime
            )
            return StepResult(
                task_id=task.task_id,
                success=result.get("status") == "ok",
                data=result,
                error=result.get("error", ""),
            )
        except Exception as e:
            logger.error("Custom worker execution failed: %s", e)
            return StepResult(
                task_id=task.task_id,
                success=False,
                error=str(e),
                data={},
            )

    def is_sensitive(self, task: TaskItem) -> bool:
        """Custom agent calls are not sensitive by default."""
        return False
