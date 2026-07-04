"""Logging Plugin: records all tool executions."""

from __future__ import annotations

import logging
import time
from agentos.plugins.manager import PluginManager, HookResult

logger = logging.getLogger(__name__)


class LoggingPlugin:
    """Logs all tool calls and their results."""

    def _register_hooks(self, pm: PluginManager) -> None:
        pm.register_hook("pre_tool_call", self.log_start, priority=50, name="log_start")
        pm.register_hook("post_tool_call", self.log_end, priority=50, name="log_end")

    def log_start(self, context: dict) -> HookResult:
        task = context.get("task")
        if task:
            logger.info("[LOG] Starting task %d: %s.%s - %s",
                        task.task_id, task.worker, task.action, task.description)
        return HookResult()

    def log_end(self, context: dict) -> HookResult:
        task = context.get("task")
        result = context.get("result")
        if task and result:
            status = "✓" if result.success else "✗"
            logger.info("[LOG] %s Task %d: %s (%dms)",
                        status, task.task_id, task.description, result.duration_ms)
        return HookResult()
