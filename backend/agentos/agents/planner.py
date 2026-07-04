"""Planner Agent: decomposes user intent into structured task plans.

Phase 3 (v1.0): Wraps the SupervisorAgent planning logic with agent lifecycle
management, inter-agent messaging, and re-planning support.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from agentos.agents.base import BaseAgent, AgentRole, AgentState, AgentMessage
from agentos.core.models import TaskPlan

if TYPE_CHECKING:
    from agentos.llm.deepseek import DeepSeekClient

logger = logging.getLogger(__name__)


class PlannerAgent(BaseAgent):
    """Plans task decomposition using LLM.

    Responsibilities:
    1. Receive user command + screen state + memory context
    2. Call LLM to decompose into TaskPlan
    3. Support re-planning when Reviewer detects failures
    4. Emit plan via AgentMessage to Coordinator
    """

    role = AgentRole.PLANNER

    def __init__(self, llm: "DeepSeekClient | None" = None) -> None:
        super().__init__("Planner")
        self._llm = llm
        self._plan_count = 0

    async def plan(self, user_command: str, screen_summary: str,
                   memory_context: str = "") -> TaskPlan:
        """Generate a task plan from user command."""
        self.set_state(AgentState.THINKING, "planning", f"command: {user_command[:60]}")

        try:
            # Delegate to the supervisor's LLM planning
            from agentos.supervisor.supervisor import SupervisorAgent
            supervisor = SupervisorAgent(self._llm)
            plan = await supervisor.plan(user_command, screen_summary, memory_context)
            self._plan_count += 1

            self.set_state(AgentState.DONE, "plan_ready",
                           f"{len(plan.tasks)} tasks, confidence={plan.confidence:.2f}")
            return plan

        except Exception as e:
            self.set_state(AgentState.ERROR, "plan_failed", str(e))
            raise

    async def replan(self, original_command: str, failed_task_id: int,
                     failure_reason: str, screen_summary: str,
                     memory_context: str = "") -> TaskPlan:
        """Re-plan after a task failure, incorporating failure context.

        The replan prompt includes the failure reason so the LLM can:
        - Skip the failed step if it's non-critical
        - Use an alternative approach
        - Add additional prerequisite steps
        """
        self.set_state(AgentState.THINKING, "replanning",
                       f"task {failed_task_id} failed: {failure_reason[:80]}")

        try:
            # Build enhanced command with failure context
            enhanced = (
                f"{original_command}\n\n"
                f"[REPLAN CONTEXT] Step {failed_task_id} previously failed: {failure_reason}. "
                f"Generate an alternative plan that avoids this failure."
            )

            from agentos.supervisor.supervisor import SupervisorAgent
            supervisor = SupervisorAgent(self._llm)
            plan = await supervisor.plan(enhanced, screen_summary, memory_context)
            self._plan_count += 1

            self.set_state(AgentState.DONE, "replan_ready",
                           f"{len(plan.tasks)} tasks (replanned)")
            return plan

        except Exception as e:
            self.set_state(AgentState.ERROR, "replan_failed", str(e))
            raise

    @property
    def plan_count(self) -> int:
        return self._plan_count
