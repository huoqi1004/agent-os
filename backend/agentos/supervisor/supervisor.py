"""Supervisor Agent: intent understanding and task decomposition."""

from __future__ import annotations

import asyncio
import logging
from agentos.core.models import TaskPlan, TaskItem, StepStatus
from agentos.llm.deepseek import DeepSeekClient

logger = logging.getLogger(__name__)


class SupervisorAgent:
    """Breaks down user commands into executable task plans using DeepSeek."""

    def __init__(self, llm: DeepSeekClient) -> None:
        self._llm = llm
        self._runtime = None  # Set by runtime for conversation history access

    def set_runtime(self, runtime) -> None:
        """Set runtime reference for accessing conversation history."""
        self._runtime = runtime

    async def plan(self, user_command: str, screen_summary: str,
                   memory_context: str = "") -> TaskPlan:
        """Generate a task plan from user command."""
        logger.info("Supervisor planning: %s", user_command[:100])

        # Get conversation history for multi-turn context
        conversation_history = None
        if self._runtime:
            conversation_history = self._runtime.get_conversation_history()

        # Run LLM call in thread to avoid blocking event loop
        result = await asyncio.to_thread(
            self._llm.plan_task, user_command, screen_summary, memory_context,
            conversation_history,
        )

        plan = TaskPlan(user_command=user_command)

        if "error" in result:
            plan.needs_clarification = True
            plan.clarification_question = f"规划失败: {result['error']}"
            return plan

        # Parse structured result
        plan.intent = result.get("intent", "")
        plan.reasoning = result.get("reasoning", "")
        plan.confidence = result.get("confidence", 0.0)
        plan.needs_clarification = result.get("needs_clarification", False)
        plan.clarification_question = result.get("clarification_question", "")
        plan.direct_reply = result.get("direct_reply", "")

        # Convert plan items to TaskItem objects
        # Handle both "plan" and "tasks" keys for robustness
        plan_items = result.get("plan") or result.get("tasks") or []
        for item in plan_items:
            task = TaskItem(
                task_id=item.get("task_id", 0),
                worker=item.get("worker", ""),
                action=item.get("action", ""),
                params=item.get("params", {}),
                description=item.get("description", f"{item.get('worker')}:{item.get('action')}"),
                status=StepStatus.WAITING,
            )
            plan.tasks.append(task)

        if not plan.tasks:
            plan.needs_clarification = True
            plan.clarification_question = "未能解析任务计划，请重新描述您的指令。"

        logger.info("Supervisor plan: %d tasks, confidence=%.2f", len(plan.tasks), plan.confidence)
        return plan
