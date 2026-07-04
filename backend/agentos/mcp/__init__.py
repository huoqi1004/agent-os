"""MCP (Model Context Protocol) integration package.

Phase 3 (v1.0): Connects Agent OS to external MCP servers for tool discovery
and execution, and exposes Agent OS capabilities as MCP tools.

Components:
- protocol: JSON-RPC 2.0 message types for MCP
- client: Connects to external MCP servers, discovers tools
- server_adapter: Exposes Agent OS workers as MCP tools
"""

from agentos.mcp.protocol import (
    MCPRequest, MCPResponse, MCPTool, MCPToolList,
    MCP_CAPABILITY_TOOLS, MCP_CAPABILITY_RESOURCES,
)
from agentos.mcp.client import MCPClient, MCPToolRegistry
from agentos.mcp.server_adapter import MCPServerAdapter

__all__ = [
    "MCPRequest", "MCPResponse", "MCPTool", "MCPToolList",
    "MCP_CAPABILITY_TOOLS", "MCP_CAPABILITY_RESOURCES",
    "MCPClient", "MCPToolRegistry", "MCPServerAdapter",
]
