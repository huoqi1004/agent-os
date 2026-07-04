"""Platform detection and factory functions."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.automation.base import BaseAutomator, BaseInput
    from agentos.perception.base import BasePerception
    from agentos.hotkey import BaseHotkey


def get_platform() -> str:
    """Return 'windows' or 'linux'."""
    if sys.platform == "win32":
        return "windows"
    return "linux"


def is_wayland() -> bool:
    """Detect if running under Wayland compositor."""
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" or \
           os.environ.get("WAYLAND_DISPLAY") is not None


def is_x11() -> bool:
    return not is_wayland() and os.environ.get("DISPLAY") is not None


def create_automator() -> BaseAutomator:
    """Create platform-specific automator instance."""
    plat = get_platform()
    if plat == "windows":
        from agentos.automation.windows_automator import WindowsAutomator
        return WindowsAutomator()
    else:
        from agentos.automation.linux_automator import LinuxAutomator
        return LinuxAutomator()


def create_input() -> BaseInput:
    """Create platform-specific input instance."""
    plat = get_platform()
    if plat == "windows":
        from agentos.automation.windows_automator import WindowsInput
        return WindowsInput()
    else:
        from agentos.automation.linux_automator import LinuxInput
        return LinuxInput()


def create_perception() -> BasePerception:
    """Create platform-specific perception instance."""
    plat = get_platform()
    if plat == "windows":
        from agentos.perception.windows_screen import WindowsScreenPerception
        return WindowsScreenPerception()
    else:
        from agentos.perception.linux_screen import LinuxScreenPerception
        return LinuxScreenPerception()


def create_hotkey() -> "BaseHotkey":
    """Create platform-specific hotkey listener."""
    plat = get_platform()
    if plat == "windows":
        from agentos.hotkey import WindowsKeyboardHook
        return WindowsKeyboardHook()
    elif is_wayland():
        from agentos.hotkey import WaylandFallbackHotkey
        return WaylandFallbackHotkey()
    else:
        from agentos.hotkey import PynputHook
        return PynputHook()


def create_input_method() -> str:
    """Return detected input method: 'none', 'ibus', 'fcitx', etc."""
    if get_platform() == "windows":
        return "none"
    im = os.environ.get("GTK_IM_MODULE") or os.environ.get("QT_IM_MODULE") or ""
    return im if im else "none"
