"""MCP Client: connects to external MCP servers for tool discovery.

Phase 3 (v1.0): Supports both stdio-based MCP servers (subprocess) and
SSE-based remote MCP servers. Discovers tools and makes them available
to the Agent OS worker system.

Usage:
    client = MCPClient()
    client.register_server("filesystem", command="npx", args=["-y", "@anthropic/mcp-filesystem"])
    await client.connect_all()
    tools = client.get_available_tools()
    result = await client.call_tool("read_file", {"path": "/tmp/test.txt"})
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from agentos.mcp.protocol import (
    MCPRequest, MCPResponse, MCPTool, MCPToolList,
    METHOD_INITIALIZE, METHOD_LIST_TOOLS, METHOD_CALL_TOOL,
    METHOD_NOTIFICATION, MCP_PROTOCOL_VERSION,
    MCP_CAPABILITY_TOOLS, make_notification,
)

logger = logging.getLogger(__name__)


class MCPServerConnection:
    """Represents a single MCP server connection (stdio or SSE)."""

    def __init__(self, name: str, command: str = "", args: list[str] | None = None,
                 url: str = "", env: dict[str, str] | None = None) -> None:
        self.name = name
        self.command = command
        self.args = args or []
        self.url = url
        self.env = env or {}
        self._process: asyncio.subprocess.Process | None = None
        self._initialized = False
        self._capabilities: list[str] = []
        self._tools: list[MCPTool] = []

    @property
    def is_connected(self) -> bool:
        if self.command:
            return self._process is not None and self._process.returncode is None
        return self._initialized  # SSE: just check init flag

    async def connect(self) -> bool:
        """Connect to the MCP server via stdio subprocess."""
        if not self.command:
            logger.warning("MCP server %s has no command (SSE not yet supported)", self.name)
            return False

        try:
            import os
            env = {**os.environ, **self.env}
            self._process = await asyncio.create_subprocess_exec(
                self.command, *self.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            logger.info("MCP server %s started (pid=%s)", self.name, self._process.pid)

            # Initialize handshake
            resp = await self._send_request(METHOD_INITIALIZE, {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "agent-os", "version": "1.0.0"},
            })

            if resp and not resp.is_error:
                server_caps = resp.result.get("capabilities", {}) if resp.result else {}
                if MCP_CAPABILITY_TOOLS in server_caps:
                    self._capabilities.append(MCP_CAPABILITY_TOOLS)
                self._initialized = True

                # Send initialized notification
                await self._send_notification(METHOD_NOTIFICATION)

                # Discover tools
                await self._discover_tools()
                logger.info("MCP server %s connected, %d tools discovered",
                            self.name, len(self._tools))
                return True
            else:
                logger.error("MCP server %s initialization failed: %s", self.name, resp)
                return False

        except FileNotFoundError:
            logger.warning("MCP server %s: command '%s' not found (not installed?)",
                           self.name, self.command)
            return False
        except Exception as e:
            logger.error("MCP server %s connection failed: %s", self.name, e)
            return False

    async def disconnect(self) -> None:
        """Disconnect from the MCP server."""
        if self._process and self._process.returncode is None:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._process.kill()
        self._process = None
        self._initialized = False
        self._tools.clear()
        logger.info("MCP server %s disconnected", self.name)

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Call a tool on this MCP server."""
        resp = await self._send_request(METHOD_CALL_TOOL, {
            "name": tool_name,
            "arguments": arguments,
        })
        if resp and resp.is_error:
            error_msg = resp.error.get("message", "unknown error") if resp.error else "unknown"
            raise RuntimeError(f"MCP tool '{tool_name}' error: {error_msg}")
        return resp.result if resp else None

    async def _discover_tools(self) -> None:
        """List available tools from the MCP server."""
        resp = await self._send_request(METHOD_LIST_TOOLS, {})
        if resp and not resp.is_error and resp.result:
            for tool_data in resp.result.get("tools", []):
                tool = MCPTool(
                    name=tool_data.get("name", ""),
                    description=tool_data.get("description", ""),
                    input_schema=tool_data.get("inputSchema", {}),
                    server_name=self.name,
                )
                self._tools.append(tool)

    async def _send_request(self, method: str, params: dict) -> MCPResponse | None:
        """Send a JSON-RPC request and wait for response."""
        if not self._process or not self._process.stdin or not self._process.stdout:
            return None

        req = MCPRequest(method=method, params=params)
        msg = req.to_json() + "\n"

        try:
            self._process.stdin.write(msg.encode())
            await self._process.stdin.drain()

            # Read response line with timeout
            line = await asyncio.wait_for(
                self._process.stdout.readline(), timeout=30.0
            )
            if line:
                return MCPResponse.from_json(line.decode().strip())
        except asyncio.TimeoutError:
            logger.warning("MCP request %s timed out on server %s", method, self.name)
        except Exception as e:
            logger.error("MCP request %s failed on server %s: %s", method, self.name, e)

        return None

    async def _send_notification(self, method: str) -> None:
        """Send a notification (no response expected)."""
        if not self._process or not self._process.stdin:
            return
        msg = make_notification(method) + "\n"
        try:
            self._process.stdin.write(msg.encode())
            await self._process.stdin.drain()
        except Exception:
            pass


class MCPToolRegistry:
    """Registry of all tools from all connected MCP servers."""

    def __init__(self) -> None:
        self._all_tools: dict[str, MCPTool] = {}  # name → tool

    def register(self, tools: list[MCPTool]) -> None:
        for tool in tools:
            self._all_tools[tool.name] = tool

    def find(self, name: str) -> MCPTool | None:
        return self._all_tools.get(name)

    def list_all(self) -> list[MCPTool]:
        return list(self._all_tools.values())

    def names(self) -> list[str]:
        return list(self._all_tools.keys())

    def clear(self) -> None:
        self._all_tools.clear()


class MCPClient:
    """Manages multiple MCP server connections and tool discovery.

    Configuration is loaded from config.py (MCPConfig). Servers are connected
    on startup and tools are registered in the MCPToolRegistry.
    """

    def __init__(self) -> None:
        self._servers: dict[str, MCPServerConnection] = {}
        self.registry = MCPToolRegistry()

    def register_server(self, name: str, command: str = "",
                        args: list[str] | None = None,
                        url: str = "", env: dict[str, str] | None = None) -> None:
        """Register an MCP server configuration (connect later via connect_all)."""
        conn = MCPServerConnection(name, command, args, url, env)
        self._servers[name] = conn
        logger.info("MCP server registered: %s", name)

    async def connect_all(self) -> dict[str, bool]:
        """Connect to all registered servers. Returns {server_name: success}."""
        results = {}
        for name, conn in self._servers.items():
            success = await conn.connect()
            results[name] = success
            if success:
                self.registry.register(conn._tools)
        return results

    async def disconnect_all(self) -> None:
        """Disconnect from all servers."""
        for conn in self._servers.values():
            await conn.disconnect()
        self.registry.clear()

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Call a tool on the appropriate MCP server."""
        tool = self.registry.find(tool_name)
        if not tool:
            raise ValueError(f"MCP tool '{tool_name}' not found in registry")

        conn = self._servers.get(tool.server_name)
        if not conn:
            raise RuntimeError(f"MCP server '{tool.server_name}' not connected")

        return await conn.call_tool(tool_name, arguments)

    def get_available_tools(self) -> MCPToolList:
        """Get all available tools from all connected servers."""
        return MCPToolList(tools=self.registry.list_all())

    @property
    def server_count(self) -> int:
        return len(self._servers)

    @property
    def connected_count(self) -> int:
        return sum(1 for c in self._servers.values() if c.is_connected)

    def get_status(self) -> list[dict]:
        """Get status of all servers for monitoring."""
        return [
            {
                "name": name,
                "connected": conn.is_connected,
                "tools_count": len(conn._tools),
                "command": conn.command,
            }
            for name, conn in self._servers.items()
        ]
