"""Browser Worker: Playwright-based browser automation."""

from __future__ import annotations

import asyncio
import logging

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

from agentos.core.sensitive import is_sensitive

logger = logging.getLogger(__name__)


class BrowserWorker(BaseWorker):
    """Full browser automation using Playwright async API."""

    name = "browser"
    capabilities = ["navigate", "search", "click", "type", "extract_text",
                    "extract_data", "screenshot", "go_back", "scroll",
                    "press_key", "execute_js", "wait_for", "close"]

    def __init__(self) -> None:
        self._browser = None
        self._context = None
        self._page = None

    async def _ensure_browser(self) -> None:
        """Lazy-init Playwright browser instance."""
        if self._page is None:
            from playwright.async_api import async_playwright
            pw = await async_playwright().start()
            self._browser = await pw.chromium.launch(headless=False)
            self._context = await self._browser.new_context()
            self._page = await self._context.new_page()

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        if action == "navigate":
            return await self._navigate(task, params)
        elif action == "search":
            return await self._search(task, params)
        elif action == "click":
            return await self._click(task, params)
        elif action == "type":
            return await self._type(task, params)
        elif action in ("extract_text", "extract_data"):
            return await self._extract_text(task, params)
        elif action == "screenshot":
            return await self._screenshot(task, params)
        elif action == "go_back":
            return await self._go_back(task, params)
        elif action == "scroll":
            return await self._scroll(task, params)
        elif action == "press_key":
            return await self._press_key(task, params)
        elif action == "execute_js":
            return await self._execute_js(task, params)
        elif action == "wait_for":
            return await self._wait_for(task, params)
        elif action == "close":
            return await self._close(task, params)
        else:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Unknown action: {action}")

    def is_sensitive(self, task: TaskItem) -> bool:
        return task.action in ("click", "type")

    async def _navigate(self, task: TaskItem, params: dict) -> StepResult:
        url = params.get("url", "")
        description = task.description or f"导航到 {url}"
        try:
            await self._ensure_browser()
            await self._page.goto(url, wait_until="domcontentloaded", timeout=15000)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _search(self, task: TaskItem, params: dict) -> StepResult:
        query = params.get("query", "")
        engine = params.get("engine", "google")
        description = task.description or f"搜索: {query[:50]}"
        try:
            if engine == "google":
                url = f"https://www.google.com/search?q={query.replace(' ', '+')}"
            elif engine == "bing":
                url = f"https://www.bing.com/search?q={query.replace(' ', '+')}"
            else:
                url = f"https://www.google.com/search?q={query.replace(' ', '+')}"
            return await self._navigate(task, {"url": url, "description": description})
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _click(self, task: TaskItem, params: dict) -> StepResult:
        selector = params.get("selector", "")
        description = task.description or "点击页面元素"
        try:
            await self._ensure_browser()
            if selector:
                await self._page.click(selector, timeout=5000)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _type(self, task: TaskItem, params: dict) -> StepResult:
        selector = params.get("selector", "")
        text = params.get("text", "")
        description = task.description or f"输入: {text[:50]}"
        try:
            await self._ensure_browser()
            if selector:
                await self._page.fill(selector, text)
            else:
                # Type into focused element
                await self._page.keyboard.type(text)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _extract_text(self, task: TaskItem, params: dict) -> StepResult:
        """Extract text from page. Supports:
        - selector: CSS selector for specific elements
        - attribute: HTML attribute to extract (default: textContent)
        - wait: seconds to wait for content before extracting
        - regex: optional regex pattern to filter results
        """
        description = task.description or "提取页面文本"
        selector = params.get("selector", "body")
        attribute = params.get("attribute", "")  # empty = inner text
        wait_sec = params.get("wait", 2)
        regex = params.get("regex", "")
        try:
            await self._ensure_browser()
            # Wait for content to load
            if wait_sec:
                await asyncio.sleep(wait_sec)

            # Try to find elements by selector
            elements = await self._page.query_selector_all(selector)

            if not elements:
                # Fallback to body text
                text = await self._page.inner_text("body")
                return StepResult(task_id=task.task_id, success=True, description=description,
                                  data={"text": text[:3000], "count": 1})

            results = []
            for el in elements:
                if attribute:
                    val = await el.get_attribute(attribute) or ""
                else:
                    val = await el.inner_text()
                if val.strip():
                    results.append(val.strip())

            extracted = "\n".join(results) if results else "(no text found)"

            # Apply regex filter if provided
            if regex:
                import re
                pattern = re.compile(regex)
                filtered = pattern.findall(extracted)
                extracted = "\n".join(str(f) for f in filtered) if filtered else "(no matches)"

            return StepResult(task_id=task.task_id, success=True, description=description,
                              data={"text": extracted[:5000], "count": len(results)})
        except Exception as e:
            logger.exception("extract_text failed")
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _wait_for(self, task: TaskItem, params: dict) -> StepResult:
        """Wait for a selector or condition."""
        selector = params.get("selector", "")
        state = params.get("state", "visible")  # visible, hidden, attached
        timeout = params.get("timeout", 10000)
        description = task.description or f"等待元素: {selector}"
        try:
            await self._ensure_browser()
            await self._page.wait_for_selector(selector, state=state, timeout=timeout)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _screenshot(self, task: TaskItem, params: dict) -> StepResult:
        description = task.description or "浏览器截图"
        try:
            await self._ensure_browser()
            img_bytes = await self._page.screenshot(full_page=True)
            return StepResult(task_id=task.task_id, success=True, description=description,
                              data={"screenshot_base64": img_bytes.hex()})
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _go_back(self, task: TaskItem, params: dict) -> StepResult:
        description = task.description or "浏览器后退"
        try:
            await self._ensure_browser()
            await self._page.go_back(wait_until="domcontentloaded", timeout=10000)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _scroll(self, task: TaskItem, params: dict) -> StepResult:
        description = task.description or "页面滚动"
        try:
            await self._ensure_browser()
            delta = params.get("delta", 500)
            await self._page.mouse.wheel(0, delta)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _press_key(self, task: TaskItem, params: dict) -> StepResult:
        key = params.get("key", "")
        description = task.description or f"按键: {key}"
        try:
            await self._ensure_browser()
            await self._page.keyboard.press(key)
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _execute_js(self, task: TaskItem, params: dict) -> StepResult:
        js = params.get("js", "")
        description = task.description or "执行JavaScript"
        try:
            await self._ensure_browser()
            result = await self._page.evaluate(js)
            return StepResult(task_id=task.task_id, success=True, description=description,
                              data={"result": str(result)[:1000]})
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    async def _close(self, task: TaskItem, params: dict) -> StepResult:
        description = task.description or "关闭浏览器"
        try:
            if self._page:
                await self._page.close()
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
            self._page = None
            self._context = None
            self._browser = None
            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))
