"""Input Worker: keyboard and mouse input."""

from __future__ import annotations

import asyncio
import logging

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

from agentos.core.sensitive import is_sensitive

logger = logging.getLogger(__name__)


class InputWorker(BaseWorker):
    """Simulate keyboard and mouse input."""

    name = "input"
    capabilities = ["type_text", "press_keys", "click_at", "paste"]

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        if action == "type_text":
            return await asyncio.to_thread(self._type_text, task, params, input_engine)
        elif action == "press_keys":
            return await asyncio.to_thread(self._press_keys, task, params, input_engine)
        elif action == "click_at":
            return await asyncio.to_thread(self._click_at, task, params, input_engine)
        elif action == "paste":
            return await asyncio.to_thread(self._paste, task, params, input_engine)
        else:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Unknown action: {action}")

    def is_sensitive(self, task: TaskItem) -> bool:
        return task.action in ("type_text", "press_keys", "paste")

    def _type_text(self, task: TaskItem, params: dict, input_engine: object) -> StepResult:
        text = params.get("text", "")
        interval = params.get("interval", 0.02)
        description = task.description or f"输入文本: {text[:50]}"
        logger.info("InputWorker: type '%s'", text[:50])
        try:
            input_engine.type_text(text, interval=interval)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            logger.exception("type_text failed")
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _press_keys(self, task: TaskItem, params: dict, input_engine: object) -> StepResult:
        keys = params.get("keys", [])
        if isinstance(keys, str):
            keys = keys.split("+")
        description = task.description or f"按下快捷键: {'+'.join(keys)}"
        logger.info("InputWorker: press keys %s", keys)
        try:
            input_engine.press_keys(*keys)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            logger.exception("press_keys failed")
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _click_at(self, task: TaskItem, params: dict, input_engine: object) -> StepResult:
        x = params.get("x", 0)
        y = params.get("y", 0)
        description = task.description or f"点击坐标 ({x}, {y})"
        logger.info("InputWorker: click at (%s, %s)", x, y)
        try:
            input_engine.click_at(x, y)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            logger.exception("click_at failed")
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    def _paste(self, task: TaskItem, params: dict, input_engine: object) -> StepResult:
        text = params.get("text", "")
        description = task.description or f"粘贴剪贴板: {text[:50]}"
        logger.info("InputWorker: paste '%s'", text[:50])
        try:
            input_engine.paste_text(text)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            logger.exception("paste failed")
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))
