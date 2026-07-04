"""Base classes for multi-agent system.

Phase 3 (v1.0): Formalizes Planner / Executor / Reviewer as distinct agent roles
with a communication bus and shared state tracking.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class AgentRole(str, Enum):
    PLANNER = "planner"
    EXECUTOR = "executor"
    REVIEWER = "reviewer"
    COORDINATOR = "coordinator"


class AgentState(str, Enum):
    IDLE = "idle"
    THINKING = "thinking"
    ACTING = "acting"
    WAITING = "waiting"
    DONE = "done"
    ERROR = "error"


@dataclass
class AgentMessage:
    """Typed message passed between agents via the communication bus."""

    msg_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    from_role: AgentRole = AgentRole.COORDINATOR
    to_role: AgentRole = AgentRole.PLANNER
    msg_type: str = ""  # "plan_request" / "execute_task" / "review_result" / "replan" / "done"
    content: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    parent_msg_id: str = ""  # for request-response correlation


@dataclass
class AgentActivity:
    """A single activity record for observability."""

    agent: AgentRole
    state: AgentState
    action: str = ""
    detail: str = ""
    timestamp: float = field(default_factory=time.time)
    duration_ms: int = 0


class BaseAgent:
    """Abstract base for all agents in the multi-agent system."""

    role: AgentRole = AgentRole.COORDINATOR

    def __init__(self, name: str = "") -> None:
        self.name = name or self.role.value
        self._state: AgentState = AgentState.IDLE
        self._activity_log: list[AgentActivity] = []
        self._message_handler = None  # set by coordinator

    @property
    def state(self) -> AgentState:
        return self._state

    @property
    def is_busy(self) -> bool:
        return self._state in (AgentState.THINKING, AgentState.ACTING)

    def set_state(self, state: AgentState, action: str = "", detail: str = "") -> AgentActivity:
        """Update agent state and log the activity transition."""
        prev_state = self._state
        self._state = state
        activity = AgentActivity(
            agent=self.role,
            state=state,
            action=action,
            detail=detail,
        )
        self._activity_log.append(activity)
        logger.debug("Agent %s: %s → %s (%s)", self.name, prev_state.value, state.value, action)
        return activity

    def get_activities(self, since: float = 0.0) -> list[AgentActivity]:
        """Return activities since the given timestamp."""
        return [a for a in self._activity_log if a.timestamp >= since]

    def reset(self) -> None:
        """Reset agent to idle state for a new task."""
        self._state = AgentState.IDLE
