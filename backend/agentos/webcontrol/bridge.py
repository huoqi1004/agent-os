"""Web Control Bridge: enables browser-based remote control of Agent OS.

Phase 4 (v2.0): Provides a secondary WebSocket endpoint that web clients
can connect to for real-time monitoring and control.

Features:
- Live screen state streaming (text-based UI tree)
- Command submission from web browser
- Real-time step/card updates
- Screenshot viewing
- Multi-device support (phone, tablet, another PC)

Security:
- Separate auth token from local desktop client
- Optional password protection for remote access
- All actions go through the same security hooks as local commands
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

from agentos.core.models import WSMessage

if TYPE_CHECKING:
    from agentos.runtime import AgentOSRuntime

logger = logging.getLogger(__name__)


@dataclass
class RemoteSession:
    """A remote web client session."""

    session_id: str = ""
    client_type: str = "web"  # "web" / "mobile" / "tablet"
    user_agent: str = ""
    connected_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    ip_address: str = ""
    is_authenticated: bool = False

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "client_type": self.client_type,
            "connected_at": self.connected_at,
            "last_activity": self.last_activity,
            "ip_address": self.ip_address,
            "is_authenticated": self.is_authenticated,
        }


class WebControlBridge:
    """Bridges web browser clients to the Agent OS runtime.

    This runs alongside the main FastAPI server but on a separate
    WebSocket path (/webcontrol/ws) to distinguish remote clients
    from local desktop clients.

    Remote clients can:
    1. View real-time screen state (text summary)
    2. Submit commands
    3. View execution progress
    4. View screenshots
    5. Control (pause/resume/cancel) — if permitted
    """

    def __init__(self, runtime: "AgentOSRuntime | None" = None) -> None:
        self._rt = runtime
        self._sessions: dict[str, RemoteSession] = {}
        self._ws_clients: dict[str, Any] = {}  # session_id → WebSocket
        self._password: str = ""  # optional password for remote access
        self._allow_control: bool = True  # whether remote clients can send commands
        self._screen_update_interval: float = 2.0  # seconds between screen state pushes
        self._screen_update_task: asyncio.Task | None = None

    def configure(self, password: str = "", allow_control: bool = True,
                  screen_interval: float = 2.0) -> None:
        """Configure the web control bridge."""
        self._password = password
        self._allow_control = allow_control
        self._screen_update_interval = screen_interval

    async def handle_connection(self, ws, session_id: str = "") -> None:
        """Handle a new web client WebSocket connection."""
        if not session_id:
            import secrets
            session_id = secrets.token_hex(8)

        session = RemoteSession(
            session_id=session_id,
            ip_address=getattr(ws, 'client', None).host if hasattr(ws, 'client') and ws.client else "unknown",
            user_agent=getattr(ws, 'headers', {}).get('user-agent', ''),
        )
        self._sessions[session_id] = session
        self._ws_clients[session_id] = ws

        logger.info("Web control client connected: %s (total: %d)",
                     session_id, len(self._sessions))

        # Send initial state
        await self._send_to_client(session_id, {
            "type": "connected",
            "session_id": session_id,
            "server_info": self._get_server_info(),
        })

        # Push current screen state
        await self._push_screen_state(session_id)

        try:
            while True:
                data = await ws.receive_json()
                await self._handle_message(session_id, data)
        except Exception:
            pass
        finally:
            self._sessions.pop(session_id, None)
            self._ws_clients.pop(session_id, None)
            logger.info("Web control client disconnected: %s", session_id)

    async def _handle_message(self, session_id: str, data: dict) -> None:
        """Handle a message from a web client."""
        session = self._sessions.get(session_id)
        if not session:
            return

        session.last_activity = time.time()
        msg_type = data.get("type", "")

        # Authenticate if password is set
        if self._password and not session.is_authenticated:
            if msg_type == "auth":
                password = data.get("password", "")
                if hmac.compare_digest(str(password), str(self._password)):
                    session.is_authenticated = True
                    await self._send_to_client(session_id, {"type": "auth_ok"})
                else:
                    await self._send_to_client(session_id, {
                        "type": "auth_failed",
                        "error": "Invalid password",
                    })
                return
            else:
                await self._send_to_client(session_id, {
                    "type": "auth_required",
                    "message": "Password authentication required",
                })
                return

        if msg_type == "command" and self._allow_control:
            text = data.get("text", "")
            if text and self._rt:
                await self._send_to_client(session_id, {
                    "type": "command_accepted",
                    "text": text[:100],
                })
                # Run command through the runtime
                result = await self._rt.run_command(text)
                await self._send_to_client(session_id, {
                    "type": "task_complete",
                    "result": result,
                })

        elif msg_type == "get_screen":
            await self._push_screen_state(session_id)

        elif msg_type == "get_screenshot" and self._rt:
            try:
                import asyncio
                path = await asyncio.to_thread(self._rt.automator.screenshot)
                with open(path, 'rb') as f:
                    img_b64 = base64.b64encode(f.read()).decode()
                await self._send_to_client(session_id, {
                    "type": "screenshot",
                    "image": f"data:image/png;base64,{img_b64}",
                })
            except Exception as e:
                await self._send_to_client(session_id, {
                    "type": "error",
                    "error": f"Screenshot failed: {e}",
                })

        elif msg_type == "control" and self._allow_control:
            action = data.get("action", "")
            if action == "pause" and self._rt:
                await self._rt.coordinator.pause()
            elif action == "resume" and self._rt:
                await self._rt.coordinator.resume()
            elif action == "cancel" and self._rt:
                await self._rt.coordinator.cancel()

        elif msg_type == "get_stats" and self._rt:
            await self._send_to_client(session_id, {
                "type": "stats",
                "data": self._rt.get_stats(),
            })

        elif msg_type == "get_traces" and self._rt:
            traces = self._rt.tracer.get_recent_traces(limit=10)
            await self._send_to_client(session_id, {
                "type": "traces",
                "data": traces,
            })

    async def _push_screen_state(self, session_id: str) -> None:
        """Push current screen state to a client."""
        if not self._rt:
            return
        try:
            import asyncio
            summary = await asyncio.to_thread(
                self._rt.perception.get_screen_summary
            )
            await self._send_to_client(session_id, {
                "type": "screen_state",
                "summary": summary[:4000],
                "timestamp": time.time(),
            })
        except Exception as e:
            logger.debug("Screen state push failed: %s", e)

    async def _send_to_client(self, session_id: str, data: dict) -> None:
        """Send a message to a specific client."""
        ws = self._ws_clients.get(session_id)
        if ws:
            try:
                await ws.send_json(data)
            except Exception:
                self._sessions.pop(session_id, None)
                self._ws_clients.pop(session_id, None)

    async def broadcast(self, msg: WSMessage) -> None:
        """Broadcast a message to all connected web clients."""
        data = msg.to_dict()
        for session_id in list(self._sessions.keys()):
            await self._send_to_client(session_id, data)

    def _get_server_info(self) -> dict:
        """Get server info for initial connection."""
        info = {
            "name": "Agent OS",
            "version": "2.0.0",
            "platform": self._rt.platform if self._rt else "unknown",
        }
        if self._rt:
            info["workers"] = list(self._rt.workers.keys())
            info["skills_count"] = self._rt.skill_registry.count()
            info["tracer_stats"] = self._rt.tracer.get_stats()
        return info

    def get_session_count(self) -> int:
        return len(self._sessions)

    def get_sessions(self) -> list[dict]:
        return [s.to_dict() for s in self._sessions.values()]

    async def start_screen_updates(self) -> None:
        """Start periodic screen state updates to all clients."""
        if self._screen_update_task:
            return
        self._screen_update_task = asyncio.create_task(self._screen_update_loop())

    async def stop_screen_updates(self) -> None:
        """Stop periodic screen updates."""
        if self._screen_update_task:
            self._screen_update_task.cancel()
            self._screen_update_task = None

    async def _screen_update_loop(self) -> None:
        """Periodically push screen state to all clients."""
        while True:
            await asyncio.sleep(self._screen_update_interval)
            for session_id in list(self._sessions.keys()):
                await self._push_screen_state(session_id)

    def get_stats(self) -> dict:
        return {
            "connected_clients": self.get_session_count(),
            "sessions": self.get_sessions(),
            "allow_control": self._allow_control,
            "password_protected": bool(self._password),
        }
