"""UIA Worker: UI control operations (click, get text, invoke, etc.)."""

from __future__ import annotations

import asyncio
import logging

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

from agentos.core.sensitive import is_sensitive

logger = logging.getLogger(__name__)


class UIAWorker(BaseWorker):
    """Interact with UI controls via the platform automator."""

    name = "uia"
    capabilities = ["find_element", "click_element", "get_text", "invoke", "scroll"]

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        if action == "find_element":
            return await asyncio.to_thread(self._find, task, params, automator)
        elif action == "click_element":
            return await asyncio.to_thread(self._click, task, params, automator)
        elif action == "get_text":
            return await asyncio.to_thread(self._get_text, task, params, automator)
        elif action == "invoke":
            return await asyncio.to_thread(self._invoke, task, params, automator)
        elif action == "scroll":
            return await asyncio.to_thread(self._scroll, task, params, automator)
        else:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Unknown action: {action}")

    def is_sensitive(self, task: TaskItem) -> bool:
        return task.action in ("click_element", "invoke")

    def _find(self, task: TaskItem, params: dict, automator: object) -> StepResult:
        criteria = params.get("criteria", {})
        description = task.description or f"查找元素: {criteria}"
        try:
            element = automator.find_element(criteria)
            if element:
                return StepResult(task_id=task.task_id, success=True,
                                  description=f"找到元素: {element.name or element.role}",
                                  data={"element": {"name": element.name, "role": element.role}})
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error="元素未找到")
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _click(self, task: TaskItem, params: dict, automator: object) -> StepResult:
        description = task.description or "点击控件"
        try:
            # Try to find element first
            criteria = params.get("criteria", {})
            element = automator.find_element(criteria) if criteria else None
            if element:
                automator.click_element(element)
                return StepResult(task_id=task.task_id, success=True, description=description)
            # Fallback: click by coordinates
            x = params.get("x")
            y = params.get("y")
            if x is not None and y is not None:
                input_engine = automator  # may need separate input engine
                input_engine.click_at(x, y)
                return StepResult(task_id=task.task_id, success=True, description=description)
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error="未指定控件或坐标")
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _get_text(self, task: TaskItem, params: dict, automator: object) -> StepResult:
        description = task.description or "获取控件文本"
        try:
            criteria = params.get("criteria", {})
            element = automator.find_element(criteria) if criteria else None
            if element:
                text = automator.get_element_text(element)
                return StepResult(task_id=task.task_id, success=True,
                                  description=f"文本: {text[:100]}", data={"text": text})
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error="元素未找到")
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _invoke(self, task: TaskItem, params: dict, automator: object) -> StepResult:
        description = task.description or "调用控件动作"
        try:
            criteria = params.get("criteria", {})
            element = automator.find_element(criteria) if criteria else None
            if element:
                automator.invoke_element(element)
                return StepResult(task_id=task.task_id, success=True, description=description)
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error="元素未找到")
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _scroll(self, task: TaskItem, params: dict, automator: object) -> StepResult:
        direction = params.get("direction", "down")
        amount = params.get("amount", 3)
        description = task.description or f"滚动 {direction}"
        try:
            import pyautogui
            pyautogui.scroll(-amount if direction == "down" else amount)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))
