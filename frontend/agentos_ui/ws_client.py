"""WebSocket client for Agent OS frontend."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

try:
    import websockets
except ImportError:
    websockets = None
    logger.error("websockets not installed")


class WSClient(QObject):
    """WebSocket client that communicates with the Agent OS backend.
    
    Emits Qt signals for each message type, so the UI can react.
    """

    connected = Signal()
    disconnected = Signal()
    step_update = Signal(dict)
    step_complete = Signal(dict)
    task_plan = Signal(dict)
    task_complete = Signal(dict)
    confirm_request = Signal(dict)
    clarification_request = Signal(dict)
    state_change = Signal(dict)
    voice_status = Signal(dict)
    voice_result = Signal(dict)
    # Phase 3: Trace events for observability
    trace_start = Signal(dict)
    trace_end = Signal(dict)
    span_start = Signal(dict)
    span_end = Signal(dict)
    trace_event = Signal(dict)
    error = Signal(str)

    def __init__(self, url: str = "ws://127.0.0.1:8765/ws") -> None:
        super().__init__()
        self._url = url
        self._ws = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._connected = False
        self._auth_token: str = ""

    @property
    def is_connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        """Start the WebSocket client in a background thread."""
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the client."""
        self._running = False
        if self._loop:
            asyncio.run_coroutine_threadsafe(self._close(), self._loop)

    def _run_loop(self) -> None:
        """Run the asyncio event loop in background."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._connect_and_listen())

    async def _fetch_auth_token(self) -> None:
        """Fetch auth token from backend REST API (localhost only)."""
        try:
            import urllib.request
            import json as _json
            req = urllib.request.Request("http://127.0.0.1:8765/api/auth/token")
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = _json.loads(resp.read())
                self._auth_token = data.get("token", "")
                logger.info("Auth token acquired from backend")
        except Exception as e:
            logger.warning("Failed to fetch auth token: %s. Connecting without auth.", e)

    async def _connect_and_listen(self) -> None:
        """Connect to the server and listen for messages."""
        if not websockets:
            return

        # First, fetch auth token from backend
        await self._fetch_auth_token()

        retry_delay = 1
        while self._running:
            try:
                # Connect with auth token in query parameter
                ws_url = f"{self._url}?token={self._auth_token}" if self._auth_token else self._url
                self._ws = await websockets.connect(ws_url)
                self._connected = True
                retry_delay = 1
                self.connected.emit()
                logger.info("WebSocket connected to %s", self._url)

                async for raw in self._ws:
                    try:
                        data = json.loads(raw)
                        self._dispatch(data)
                    except json.JSONDecodeError:
                        logger.warning("Invalid JSON: %s", raw[:100])
                    except Exception:
                        logger.exception("Error processing message")

            except Exception as e:
                if self._running:
                    logger.warning("WebSocket disconnected: %s. Retrying in %ds", e, retry_delay)
                    self._connected = False
                    self.disconnected.emit()
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(retry_delay * 2, 30)

    async def _close(self) -> None:
        if self._ws:
            await self._ws.close()

    def _dispatch(self, data: dict) -> None:
        """Dispatch a message to the appropriate signal."""
        msg_type = data.get("type", "")
        msg_data = data.get("data", {})

        if msg_type == "step_update":
            self.step_update.emit(msg_data)
        elif msg_type == "step_complete":
            self.step_complete.emit(msg_data)
        elif msg_type == "task_plan":
            self.task_plan.emit(msg_data)
        elif msg_type == "task_complete":
            self.task_complete.emit(msg_data)
        elif msg_type == "confirm_request":
            self.confirm_request.emit(msg_data)
        elif msg_type == "clarification_request":
            self.clarification_request.emit(msg_data)
        elif msg_type == "state_change":
            self.state_change.emit(msg_data)
        elif msg_type == "voice_status":
            self.voice_status.emit(msg_data)
        elif msg_type == "voice_result":
            self.voice_result.emit(msg_data)
        elif msg_type == "trace_trace_start":
            self.trace_start.emit(msg_data)
        elif msg_type == "trace_trace_end":
            self.trace_end.emit(msg_data)
        elif msg_type == "trace_span_start":
            self.span_start.emit(msg_data)
        elif msg_type == "trace_span_end":
            self.span_end.emit(msg_data)
        elif msg_type == "trace_trace_event":
            self.trace_event.emit(msg_data)
        elif msg_type == "error":
            self.error.emit(msg_data.get("message", "Unknown error"))

    def send_command(self, text: str) -> None:
        """Send a text command."""
        self._send({"type": "command", "text": text, "source": "text"})

    def send_voice(self, audio_b64: str) -> None:
        """Send voice data for transcription."""
        self._send({"type": "voice_data", "audio_b64": audio_b64})

    def send_confirm(self, task_id: str, confirmed: bool, skip_future: bool = False) -> None:
        """Send confirmation response.

        Args:
            task_id: Task ID being confirmed
            confirmed: Whether the user confirmed or denied
            skip_future: If True, skip future confirmations for similar actions
        """
        self._send({
            "type": "confirm_response",
            "task_id": task_id,
            "confirmed": confirmed,
            "skip_future": skip_future,
        })

    def send_control(self, action: str) -> None:
        """Send control command (pause/resume/cancel)."""
        self._send({"type": "control", "action": action})

    def send_steer(self, text: str) -> None:
        """Send a steer instruction."""
        self._send({"type": "steer", "text": text})

    def _send(self, data: dict) -> None:
        """Send a message via WebSocket."""
        if self._loop and self._ws:
            asyncio.run_coroutine_threadsafe(
                self._ws.send(json.dumps(data)), self._loop
            )
