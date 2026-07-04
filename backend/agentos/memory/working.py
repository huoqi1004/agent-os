"""Working Memory: in-memory context for the current task."""

from __future__ import annotations

import time
from collections import deque
from typing import Any


class WorkingMemory:
    """In-memory working memory for the current task session.

    Holds:
    - Current task context
    - Recent observations (last N steps)
    - Active plan
    - Temporary variables
    """

    def __init__(self, max_steps: int = 20) -> None:
        self._steps: deque[dict] = deque(maxlen=max_steps)
        self._context: dict[str, Any] = {}
        self._active_plan: dict | None = None
        self._variables: dict[str, Any] = {}

    def add_step(self, step: dict) -> None:
        """Add a step to the working memory."""
        step["timestamp"] = step.get("timestamp", time.time())
        self._steps.append(step)

    def get_steps(self) -> list[dict]:
        """Get all steps in working memory."""
        return list(self._steps)

    def set_context(self, key: str, value: Any) -> None:
        """Set a context variable."""
        self._context[key] = value

    def get_context(self, key: str, default: Any = None) -> Any:
        """Get a context variable."""
        return self._context.get(key, default)

    def set_variable(self, key: str, value: Any) -> None:
        """Set a temporary variable."""
        self._variables[key] = value

    def get_variable(self, key: str, default: Any = None) -> Any:
        return self._variables.get(key, default)

    def set_active_plan(self, plan: dict) -> None:
        self._active_plan = plan

    def get_active_plan(self) -> dict | None:
        return self._active_plan

    def clear(self) -> None:
        """Clear all working memory."""
        self._steps.clear()
        self._context.clear()
        self._active_plan = None
        self._variables.clear()

    def to_summary(self) -> str:
        """Format working memory as text for prompt injection."""
        lines = []
        if self._active_plan:
            lines.append(f"当前计划: {self._active_plan.get('intent', '')}")
        if self._steps:
            lines.append("最近步骤:")
            for step in self._steps[-5:]:
                status = "✓" if step.get("success") else "✗"
                lines.append(f"  {status} {step.get('worker_name', '')}.{step.get('action', '')}")
        if self._variables:
            lines.append(f"变量: {self._variables}")
        return "\n".join(lines)
