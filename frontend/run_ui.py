"""Main UI entry point for Agent OS frontend.

Phase 5 (v2.0): Unified multi-page application with sidebar navigation.
Replaces the scattered independent windows with a single QMainWindow
containing login, dashboard, chat, sub-agents, knowledge base, and settings.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from agentos_ui.theme import apply_dark_theme
from agentos_ui.main_window import UnifiedMainWindow
from agentos_ui.ws_client import WSClient
from agentos_ui.tray import SystemTray
from agentos_ui.confirm_dialog import ConfirmDialog
from agentos_ui.hotkey import create_hotkey

logger = logging.getLogger(__name__)


class AgentOSApp:
    """Unified Agent OS application controller."""

    def __init__(self) -> None:
        self.app: QApplication | None = None
        self.window: UnifiedMainWindow | None = None
        self.ws_client: WSClient | None = None
        self.tray: SystemTray | None = None
        self.hotkey = None

    def run(self) -> int:
        """Start the application."""
        self.app = QApplication(sys.argv)
        self.app.setApplicationName("Agent OS")
        self.app.setQuitOnLastWindowClosed(False)

        # Apply dark theme
        apply_dark_theme(self.app)

        # Create unified main window
        self.window = UnifiedMainWindow()
        self.window.show()

        # Create WebSocket client
        self.ws_client = WSClient()
        self.window.set_ws_client(self.ws_client)

        # Connect WS client signals
        self._connect_signals()

        # Create system tray
        self.tray = SystemTray(self.window)
        self.tray.show_action.triggered.connect(self._show_window)
        self.tray.quit_action.triggered.connect(self._quit)

        # Start WebSocket client
        self.ws_client.start()

        # Register global hotkeys
        try:
            self.hotkey = create_hotkey()
            self.hotkey.overlay_toggle.connect(self._toggle_window)
            self.hotkey.voice_toggle.connect(self._toggle_voice)
            self.hotkey.pause_toggle.connect(self._toggle_pause)
            self.hotkey.cancel_task.connect(self._cancel_task)
            self.hotkey.start()
        except Exception as e:
            logger.warning("Failed to register hotkeys: %s", e)

        logger.info("Agent OS UI started (unified mode)")
        return self.app.exec()

    def _connect_signals(self) -> None:
        """Connect WebSocket signals to UI handlers."""
        if not self.ws_client or not self.window:
            return

        # WS confirm requests → show dialog
        self.ws_client.confirm_request.connect(self._on_confirm_request)
        self.ws_client.clarification_request.connect(self._on_clarification)

    def _show_window(self) -> None:
        """Show and raise the main window."""
        if self.window:
            self.window.show()
            self.window.raise_()
            self.window.activateWindow()

    def _toggle_window(self) -> None:
        """Toggle main window visibility."""
        if not self.window:
            return
        if self.window.isVisible():
            self.window.hide()
        else:
            self.window.show()
            self.window.raise_()

    def _toggle_voice(self) -> None:
        """Toggle voice recording."""
        # TODO: integrate voice bar
        logger.info("Voice toggle requested")

    def _toggle_pause(self) -> None:
        """Toggle task pause/resume."""
        if self.ws_client:
            self.ws_client.send_control("pause")

    def _cancel_task(self) -> None:
        """Cancel current task."""
        if self.ws_client:
            self.ws_client.send_control("cancel")

    def _on_confirm_request(self, data: dict) -> None:
        """Handle sensitive operation confirmation."""
        task_id = str(data.get("task_id", ""))
        action = data.get("action", "")
        reason = data.get("reason", "")
        description = data.get("description", "")
        detail = reason or description

        dialog = ConfirmDialog(task_id=task_id, action=action, detail=detail)
        dialog.confirmed.connect(
            lambda tid, skip: self.ws_client.send_confirm(tid, True, skip)
        )
        dialog.rejected.connect(
            lambda: self.ws_client.send_confirm(task_id, False)
        )
        dialog.exec()

    def _on_clarification(self, data: dict) -> None:
        """Handle clarification request."""
        question = data.get("question", "")
        # For now, show as a message in the chat page
        logger.info("Clarification needed: %s", question)

    def _quit(self) -> None:
        """Quit the application."""
        if self.ws_client:
            self.ws_client.stop()
        if self.hotkey:
            self.hotkey.stop()
        if self.app:
            self.app.quit()


def main() -> None:
    """Entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    app = AgentOSApp()
    sys.exit(app.run())


if __name__ == "__main__":
    main()
