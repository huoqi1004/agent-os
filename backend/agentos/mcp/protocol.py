"""MCP Protocol: JSON-RPC 2.0 message types and constants.

Implements the Model Context Protocol specification for tool discovery
and invocation. Based on the MCP specification from Anthropic.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any


# ── Protocol Constants ────────────────────────────────────────────────────

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_CAPABILITY_TOOLS = "tools"
MCP_CAPABILITY_RESOURCES = "resources"
MCP_CAPABILITY_PROMPTS = "prompts"
MCP_CAPABILITY_LOGGING = "logging"

# JSON-RPC method names
METHOD_INITIALIZE = "initialize"
METHOD_LIST_TOOLS = "tools/list"
METHOD_CALL_TOOL = "tools/call"
METHOD_LIST_RESOURCES = "resources/list"
METHOD_READ_RESOURCE = "resources/read"
METHOD_NOTIFICATION = "notifications/initialized"


# ── Data Structures ───────────────────────────────────────────────────────

@dataclass
class MCPTool:
    """Represents a tool discovered from an MCP server."""

    name: str = ""
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    server_name: str = ""  # which MCP server provides this tool

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "server": self.server_name,
        }


@dataclass
class MCPToolList:
    """Collection of tools from multiple MCP servers."""

    tools: list[MCPTool] = field(default_factory=list)

    def find(self, name: str) -> MCPTool | None:
        for t in self.tools:
            if t.name == name:
                return t
        return None

    def names(self) -> list[str]:
        return [t.name for t in self.tools]


@dataclass
class MCPRequest:
    """JSON-RPC 2.0 request for MCP."""

    method: str
    params: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_json(self) -> str:
        return json.dumps({
            "jsonrpc": "2.0",
            "id": self.id,
            "method": self.method,
            "params": self.params,
        })

    @classmethod
    def from_json(cls, data: str) -> "MCPRequest":
        obj = json.loads(data)
        return cls(
            method=obj.get("method", ""),
            params=obj.get("params", {}),
            id=str(obj.get("id", "")),
        )


@dataclass
class MCPResponse:
    """JSON-RPC 2.0 response from MCP."""

    id: str = ""
    result: Any = None
    error: dict[str, Any] | None = None

    def to_json(self) -> str:
        msg = {"jsonrpc": "2.0", "id": self.id}
        if self.error:
            msg["error"] = self.error
        else:
            msg["result"] = self.result
        return json.dumps(msg)

    @classmethod
    def from_json(cls, data: str) -> "MCPResponse":
        obj = json.loads(data)
        return cls(
            id=str(obj.get("id", "")),
            result=obj.get("result"),
            error=obj.get("error"),
        )

    @property
    def is_error(self) -> bool:
        return self.error is not None


def make_notification(method: str, params: dict | None = None) -> str:
    """Create a JSON-RPC notification (no id, no response expected)."""
    return json.dumps({
        "jsonrpc": "2.0",
        "method": method,
        "params": params or {},
    })
