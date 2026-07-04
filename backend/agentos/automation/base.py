"""Automation base classes (cross-platform)."""

from __future__ import annotations

import abc
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.core.models import WindowInfo, ElementInfo


class BaseAutomator(abc.ABC):
    """Abstract base for cross-platform UI automation."""

    @abc.abstractmethod
    def get_active_window(self) -> "WindowInfo | None":
        """Get the currently active/focused window."""

    @abc.abstractmethod
    def get_all_windows(self) -> "list[WindowInfo]":
        """Enumerate all visible windows."""

    @abc.abstractmethod
    def get_element_tree(self, window: "WindowInfo | None" = None) -> "list[ElementInfo]":
        """Get the UI element tree for a window (or active window)."""

    @abc.abstractmethod
    def find_element(self, criteria: dict) -> "ElementInfo | None":
        """Find a UI element matching criteria.
        Criteria keys: name, role, control_type, class_name, index.
        """

    @abc.abstractmethod
    def click_element(self, element: "ElementInfo") -> bool:
        """Click a UI element."""

    @abc.abstractmethod
    def get_element_text(self, element: "ElementInfo") -> str:
        """Get the text content of a UI element."""

    @abc.abstractmethod
    def invoke_element(self, element: "ElementInfo") -> bool:
        """Invoke an element's default action (e.g., button click)."""

    @abc.abstractmethod
    def screenshot(self, region: tuple[int, int, int, int] | None = None) -> bytes | None:
        """Take a screenshot. Returns PNG bytes or None."""

    @abc.abstractmethod
    def list_apps(self) -> "list[WindowInfo]":
        """List running applications."""


class BaseInput(abc.ABC):
    """Abstract base for cross-platform input simulation."""

    @abc.abstractmethod
    def type_text(self, text: str, interval: float = 0.02) -> None:
        """Type text character by character."""

    @abc.abstractmethod
    def paste_text(self, text: str) -> None:
        """Paste text via clipboard (handles Chinese on Linux)."""

    @abc.abstractmethod
    def press_keys(self, *keys: str) -> None:
        """Press key combination (e.g., press_keys('ctrl', 's'))."""

    @abc.abstractmethod
    def click_at(self, x: int, y: int) -> None:
        """Click at screen coordinates."""

    @abc.abstractmethod
    def move_to(self, x: int, y: int) -> None:
        """Move mouse to screen coordinates."""


def create_automator() -> BaseAutomator:
    """Factory: create platform-specific automator instance."""
    import sys
    if sys.platform == "win32":
        from agentos.automation.windows_automator import WindowsAutomator
        return WindowsAutomator()
    else:
        from agentos.automation.linux_automator import LinuxAutomator
        return LinuxAutomator()


def create_input() -> BaseInput:
    """Factory: create platform-specific input instance."""
    import sys
    if sys.platform == "win32":
        from agentos.automation.windows_automator import WindowsInput
        return WindowsInput()
    else:
        from agentos.automation.linux_automator import LinuxInput
        return LinuxInput()
