"""Task state machine for Agent OS."""

from __future__ import annotations

import logging
from agentos.core.models import TaskStatus

logger = logging.getLogger(__name__)

# Valid transitions: (from_state, to_state)
VALID_TRANSITIONS = {
    TaskStatus.IDLE: {TaskStatus.PLANNING, TaskStatus.ERROR},
    TaskStatus.PLANNING: {TaskStatus.EXECUTING, TaskStatus.CANCELLED, TaskStatus.ERROR},
    TaskStatus.EXECUTING: {TaskStatus.PAUSED, TaskStatus.COMPLETED, TaskStatus.ERROR, TaskStatus.CANCELLED},
    TaskStatus.PAUSED: {TaskStatus.EXECUTING, TaskStatus.CANCELLED, TaskStatus.ERROR},
    TaskStatus.COMPLETED: set(),
    TaskStatus.ERROR: {TaskStatus.IDLE},
    TaskStatus.CANCELLED: {TaskStatus.IDLE},
}


class StateMachine:
    """Simple finite-state machine for task orchestration."""

    def __init__(self, initial: TaskStatus = TaskStatus.IDLE) -> None:
        self._current: TaskStatus = initial
        self._listeners: list[callable] = []

    @property
    def current(self) -> TaskStatus:
        return self._current

    def can_transition(self, target: TaskStatus) -> bool:
        allowed = VALID_TRANSITIONS.get(self._current, set())
        return target in allowed

    def transition(self, target: TaskStatus) -> bool:
        if not self.can_transition(target):
            logger.warning("Invalid transition: %s -> %s", self._current.value, target.value)
            return False
        old = self._current
        self._current = target
        for cb in self._listeners:
            try:
                cb(old, target)
            except Exception:
                logger.exception("State change listener error")
        return True

    def on_change(self, callback: callable) -> None:
        self._listeners.append(callback)

    def reset(self) -> None:
        """Reset to IDLE without transition validation (safe from any state)."""
        old = self._current
        self._current = TaskStatus.IDLE
        if old != TaskStatus.IDLE:
            for cb in self._listeners:
                try:
                    cb(old, TaskStatus.IDLE)
                except Exception:
                    logger.exception("State change listener error")
