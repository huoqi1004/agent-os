"""Cross-platform global hotkey manager."""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


class BaseHotkey(QObject):
    """Abstract base for global hotkey listeners."""

    hotkey_triggered = Signal(str)       # emits key combo name
    voice_toggle = Signal()             # voice recording toggle
    overlay_toggle = Signal()           # show/hide overlay
    pause_toggle = Signal()             # pause/resume task
    cancel_task = Signal()              # cancel current task

    def __init__(self) -> None:
        super().__init__()
        self._running = False

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False


class WindowsKeyboardHook(BaseHotkey):
    """Windows global hotkey via 'keyboard' library."""

    def start(self) -> None:
        try:
            import keyboard
            self._running = True

            keyboard.add_hotkey('ctrl+space', lambda: self.overlay_toggle.emit())
            keyboard.add_hotkey('ctrl+alt+v', lambda: self.voice_toggle.emit())
            keyboard.add_hotkey('ctrl+alt+p', lambda: self.pause_toggle.emit())
            keyboard.add_hotkey('ctrl+alt+c', lambda: self.cancel_task.emit())

            logger.info("Windows hotkeys registered")
        except ImportError:
            logger.error("keyboard library not installed. Hotkeys disabled.")


class PynputHook(BaseHotkey):
    """Linux X11 global hotkey via pynput."""

    def start(self) -> None:
        try:
            from pynput import keyboard as pk
            self._running = True
            self._listener = pk.GlobalHotKeysListener({
                '<ctrl>+<space>': lambda: self.overlay_toggle.emit(),
                '<ctrl>+<alt>+v': lambda: self.voice_toggle.emit(),
                '<ctrl>+<alt>+p': lambda: self.pause_toggle.emit(),
                '<ctrl>+<alt>+c': lambda: self.cancel_task.emit(),
            })
            self._listener.start()
            logger.info("Linux (X11) hotkeys registered via pynput")
        except ImportError:
            logger.error("pynput not installed. Hotkeys disabled.")


class WaylandFallbackHotkey(BaseHotkey):
    """Wayland fallback: global hotkeys not available, rely on in-app buttons."""

    def start(self) -> None:
        self._running = True
        logger.warning("Wayland detected: global hotkeys disabled. Use in-app buttons.")


def create_hotkey() -> BaseHotkey:
    """Factory: create platform-specific hotkey listener."""
    if sys.platform == "win32":
        return WindowsKeyboardHook()
    elif _is_wayland():
        return WaylandFallbackHotkey()
    else:
        return PynputHook()


def _is_wayland() -> bool:
    import os
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" or \
           os.environ.get("WAYLAND_DISPLAY") is not None
