"""Base Worker abstraction."""

from __future__ import annotations

import abc
import asyncio
import logging
import time
from agentos.core.models import TaskItem, StepResult

logger = logging.getLogger(__name__)


class BaseWorker(abc.ABC):
    """Abstract base class for all automation workers."""

    name: str = ""  # e.g. "app", "input", "uia", "browser"
    capabilities: list[str] = []

    @abc.abstractmethod
    async def execute(
        self,
        task: TaskItem,
        automator: object,
        input_engine: object,
    ) -> StepResult:
        """Execute a task and return the result."""

    def is_sensitive(self, task: TaskItem) -> bool:
        """Override to mark certain actions as sensitive."""
        return False

    def validate(self, task: TaskItem) -> bool:
        """Validate task parameters before execution."""
        if not task.action:
            logger.warning("Task %d has no action", task.task_id)
            return False
        return True

    async def _sleep(self, seconds: float) -> None:
        """Non-blocking sleep for use in async workers."""
        await asyncio.sleep(seconds)
