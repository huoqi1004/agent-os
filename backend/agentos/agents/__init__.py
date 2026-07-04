"""Agents package - multi-agent roles: Planner, Executor, Reviewer, Coordinator.

Phase 3 (v1.0): Formal multi-agent architecture with typed message passing.
"""

from agentos.agents.base import (
    BaseAgent, AgentRole, AgentState, AgentMessage, AgentActivity,
)
from agentos.agents.planner import PlannerAgent
from agentos.agents.executor import ExecutorAgent
from agentos.agents.reviewer import ReviewerAgent
from agentos.agents.coordinator import MultiAgentCoordinator

__all__ = [
    "BaseAgent", "AgentRole", "AgentState", "AgentMessage", "AgentActivity",
    "PlannerAgent", "ExecutorAgent", "ReviewerAgent", "MultiAgentCoordinator",
]
