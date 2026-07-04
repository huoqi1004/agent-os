"""MCP Server Adapter: exposes Agent OS capabilities as MCP tools.

Phase 3 (v1.0): Allows external MCP clients (Claude Desktop, other agents)
to discover and invoke Agent OS automation capabilities.

Exposes tools:
- launch_app: Launch a desktop application
- type_text: Type text into the active window
- click_element: Click a UI element by name/coordinates
- get_screen: Get current screen state summary
- search_web: Search the web and extract text
- list_windows: List all open windows
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, TYPE_CHECKING

from agentos.mcp.protocol import MCPTool, MCPToolList

if TYPE_CHECKING:
    from agentos.runtime import AgentOSRuntime

logger = logging.getLogger(__name__)


class MCPServerAdapter:
    """Exposes Agent OS workers as MCP tools.

    This is a lightweight in-process adapter — it doesn't start a real
    JSON-RPC server, but instead registers Agent OS tools in a format
    compatible with MCP tool schemas so they can be:
    1. Used by the MCP client to discover what Agent OS can do
    2. Potentially exposed via an actual MCP server endpoint in the future
    """

    def __init__(self, runtime: "AgentOSRuntime | None" = None) -> None:
        self._rt = runtime
        self._tools: list[MCPTool] = self._define_tools()

    def _define_tools(self) -> list[MCPTool]:
        """Define the Agent OS tools exposed via MCP."""
        return [
            MCPTool(
                name="agentos_launch_app",
                description="Launch a desktop application by name (e.g., notepad, wechat, chrome)",
                input_schema={
                    "type": "object",
                    "properties": {
                        "app": {"type": "string", "description": "Application name or alias"},
                    },
                    "required": ["app"],
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_type_text",
                description="Type text into the currently focused window. Supports Unicode (CJK).",
                input_schema={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to type"},
                        "use_clipboard": {"type": "boolean", "description": "Use clipboard paste for CJK text", "default": True},
                    },
                    "required": ["text"],
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_click",
                description="Click a UI element by name or screen coordinates",
                input_schema={
                    "type": "object",
                    "properties": {
                        "element": {"type": "string", "description": "Element name to find and click"},
                        "x": {"type": "number", "description": "X coordinate (0-1 ratio)"},
                        "y": {"type": "number", "description": "Y coordinate (0-1 ratio)"},
                        "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                    },
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_get_screen",
                description="Get a text summary of the current screen state (window list, UI tree)",
                input_schema={"type": "object", "properties": {}},
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_list_windows",
                description="List all visible desktop windows with titles and positions",
                input_schema={"type": "object", "properties": {}},
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_screenshot",
                description="Take a screenshot and return the file path",
                input_schema={"type": "object", "properties": {}},
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_search_web",
                description="Open browser and search for a query, return page text",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query"},
                        "max_results": {"type": "integer", "default": 5},
                    },
                    "required": ["query"],
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_run_command",
                description="Run a natural language command through the full Agent OS pipeline (plan + execute)",
                input_schema={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Natural language instruction"},
                    },
                    "required": ["command"],
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_search_web",
                description="Search the web and return titles, URLs, and snippets (lightweight, no browser needed)",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query"},
                        "max_results": {"type": "integer", "default": 8},
                        "engine": {"type": "string", "enum": ["bing", "google"], "default": "bing"},
                    },
                    "required": ["query"],
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_fetch_url",
                description="Fetch a URL and extract clean readable text content (no browser needed)",
                input_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL to fetch"},
                        "max_chars": {"type": "integer", "default": 8000},
                    },
                    "required": ["url"],
                },
                server_name="agent-os",
            ),
            MCPTool(
                name="agentos_search_news",
                description="Search for recent news articles on a topic",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "News search query"},
                        "max_results": {"type": "integer", "default": 8},
                    },
                    "required": ["query"],
                },
                server_name="agent-os",
            ),
        ]

    def list_tools(self) -> MCPToolList:
        """Return all available Agent OS tools."""
        return MCPToolList(tools=self._tools)

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict:
        """Execute an Agent OS tool by name.

        Returns a dict with 'content' (list of text results) and 'isError' flag,
        matching the MCP tool call response format.
        """
        if not self._rt:
            return {"content": [{"type": "text", "text": "Runtime not initialized"}], "isError": True}

        try:
            if tool_name == "agentos_launch_app":
                return await self._tool_launch_app(arguments)
            elif tool_name == "agentos_type_text":
                return await self._tool_type_text(arguments)
            elif tool_name == "agentos_click":
                return await self._tool_click(arguments)
            elif tool_name == "agentos_get_screen":
                return await self._tool_get_screen(arguments)
            elif tool_name == "agentos_list_windows":
                return await self._tool_list_windows(arguments)
            elif tool_name == "agentos_screenshot":
                return await self._tool_screenshot(arguments)
            elif tool_name == "agentos_search_web":
                return await self._tool_search_web(arguments)
            elif tool_name == "agentos_run_command":
                return await self._tool_run_command(arguments)
            elif tool_name == "agentos_search_web":
                return await self._tool_search_web(arguments)
            elif tool_name == "agentos_fetch_url":
                return await self._tool_fetch_url(arguments)
            elif tool_name == "agentos_search_news":
                return await self._tool_search_news(arguments)
            else:
                return {"content": [{"type": "text", "text": f"Unknown tool: {tool_name}"}], "isError": True}

        except Exception as e:
            logger.exception("MCP tool %s failed", tool_name)
            return {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}

    async def _tool_launch_app(self, args: dict) -> dict:
        from agentos.core.models import TaskItem, StepStatus
        task = TaskItem(task_id=0, worker="app", action="launch",
                        params={"app": args.get("app", "")}, description="MCP launch")
        worker = self._rt.workers.get("app")
        if not worker:
            return {"content": [{"type": "text", "text": "App worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        return {"content": [{"type": "text", "text": result.description or ("Launched" if result.success else result.error)}], "isError": not result.success}

    async def _tool_type_text(self, args: dict) -> dict:
        from agentos.core.models import TaskItem
        task = TaskItem(task_id=0, worker="input", action="type_text",
                        params={"text": args.get("text", ""), "use_clipboard": args.get("use_clipboard", True)},
                        description="MCP type")
        worker = self._rt.workers.get("input")
        if not worker:
            return {"content": [{"type": "text", "text": "Input worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        return {"content": [{"type": "text", "text": "Typed" if result.success else result.error}], "isError": not result.success}

    async def _tool_click(self, args: dict) -> dict:
        from agentos.core.models import TaskItem
        params = {}
        if "element" in args:
            params["element"] = args["element"]
        if "x" in args and "y" in args:
            params["x"] = args["x"]
            params["y"] = args["y"]
        if "button" in args:
            params["button"] = args["button"]
        task = TaskItem(task_id=0, worker="input", action="click",
                        params=params, description="MCP click")
        worker = self._rt.workers.get("input")
        if not worker:
            return {"content": [{"type": "text", "text": "Input worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        return {"content": [{"type": "text", "text": "Clicked" if result.success else result.error}], "isError": not result.success}

    async def _tool_get_screen(self, args: dict) -> dict:
        summary = await asyncio.to_thread(self._rt.perception.get_screen_summary)
        return {"content": [{"type": "text", "text": summary[:4000]}], "isError": False}

    async def _tool_list_windows(self, args: dict) -> dict:
        windows = await asyncio.to_thread(self._rt.automator.list_windows)
        lines = [f"  - {w.title} [{w.class_name}]" for w in windows[:20]]
        return {"content": [{"type": "text", "text": "\n".join(lines)}], "isError": False}

    async def _tool_screenshot(self, args: dict) -> dict:
        try:
            path = await asyncio.to_thread(self._rt.automator.screenshot)
            return {"content": [{"type": "text", "text": f"Screenshot saved: {path}"}], "isError": False}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"Screenshot failed: {e}"}], "isError": True}

    async def _tool_search_web(self, args: dict) -> dict:
        from agentos.core.models import TaskItem
        query = args.get("query", "")
        task = TaskItem(task_id=0, worker="browser", action="search",
                        params={"query": query}, description="MCP search")
        worker = self._rt.workers.get("browser")
        if not worker:
            return {"content": [{"type": "text", "text": "Browser worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        text = result.data.get("text", result.description) if result.data else result.description
        return {"content": [{"type": "text", "text": text or "No results"}], "isError": not result.success}

    async def _tool_run_command(self, args: dict) -> dict:
        command = args.get("command", "")
        result = await self._rt.run_command(command)
        return {"content": [{"type": "text", "text": json.dumps(result, default=str, ensure_ascii=False)[:4000]}], "isError": result.get("status") == "error"}

    async def _tool_search_web(self, args: dict) -> dict:
        """Search the web via WebWorker."""
        from agentos.core.models import TaskItem
        task = TaskItem(
            task_id=0, worker="web", action="search",
            params={"query": args.get("query", ""),
                    "max_results": args.get("max_results", 8),
                    "engine": args.get("engine", "bing")},
            description="MCP web search",
        )
        worker = self._rt.workers.get("web")
        if not worker:
            return {"content": [{"type": "text", "text": "Web worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        text = result.data.get("text", "No results") if result.data else "No results"
        return {"content": [{"type": "text", "text": text}], "isError": not result.success}

    async def _tool_fetch_url(self, args: dict) -> dict:
        """Fetch URL content via WebWorker."""
        from agentos.core.models import TaskItem
        task = TaskItem(
            task_id=0, worker="web", action="fetch",
            params={"url": args.get("url", ""),
                    "max_chars": args.get("max_chars", 8000)},
            description="MCP fetch URL",
        )
        worker = self._rt.workers.get("web")
        if not worker:
            return {"content": [{"type": "text", "text": "Web worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        text = result.data.get("text", result.error) if result.data else result.error
        return {"content": [{"type": "text", "text": text}], "isError": not result.success}

    async def _tool_search_news(self, args: dict) -> dict:
        """Search news via WebWorker."""
        from agentos.core.models import TaskItem
        task = TaskItem(
            task_id=0, worker="web", action="news",
            params={"query": args.get("query", ""),
                    "max_results": args.get("max_results", 8)},
            description="MCP news search",
        )
        worker = self._rt.workers.get("web")
        if not worker:
            return {"content": [{"type": "text", "text": "Web worker not available"}], "isError": True}
        result = await worker.execute(task, self._rt.automator, self._rt.input_engine)
        text = result.data.get("text", "No news found") if result.data else "No news found"
        return {"content": [{"type": "text", "text": text}], "isError": not result.success}
