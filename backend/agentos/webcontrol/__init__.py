"""Web Remote Control package (Phase 4 / v2.0).

Provides a WebSocket-based remote control bridge that allows
web browsers to monitor and control the Agent OS desktop instance
from any device on the local network.
"""

from agentos.webcontrol.bridge import WebControlBridge, RemoteSession

__all__ = ["WebControlBridge", "RemoteSession"]
