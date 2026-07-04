"""Windows screen perception: UIA tree → structured text."""

from __future__ import annotations

import logging
from agentos.perception.base import BasePerception
from agentos.core.models import WindowInfo, ElementInfo

logger = logging.getLogger(__name__)


class WindowsScreenPerception(BasePerception):
    """Convert Windows UIA tree to structured text summary."""

    def __init__(self, automator: object | None = None) -> None:
        self._automator = automator  # injected by runtime

    def get_screen_summary(self, max_depth: int = 3) -> str:
        """Get a structured text summary of the entire screen."""
        lines = []
        windows = self._automator.get_all_windows() if self._automator else []
        lines.append(f"=== 活跃窗口 ({len(windows)} 个) ===")
        for i, win in enumerate(windows[:10]):  # cap at 10
            lines.append(f"\n[{i+1}] 窗口: {win.title} | 类名: {win.class_name} | PID: {win.pid}")
            lines.append(f"    位置: x={win.rect[0]}, y={win.rect[1]}, w={win.rect[2]}, h={win.rect[3]}")
            lines.append(f"    可见: {win.is_visible}, 最小化: {win.is_minimized}")

            # Get element tree for this window
            elements = self._automator.get_element_tree(win) if self._automator else []
            if elements:
                lines.append("    控件树:")
                for elem in elements[:5]:
                    self._format_element(elem, lines, indent=4, depth=0, max_depth=max_depth)
        return "\n".join(lines)

    def get_active_window_summary(self) -> str:
        """Get summary of the currently active window."""
        active = self._automator.get_active_window() if self._automator else None
        if not active:
            return "无活跃窗口"
        lines = [f"=== 活跃窗口: {active.title} ==="]
        elements = self._automator.get_element_tree(active) if self._automator else []
        for elem in elements:
            self._format_element(elem, lines, indent=2, depth=0, max_depth=2)
        return "\n".join(lines)

    def _format_element(self, elem: ElementInfo, lines: list[str], indent: int,
                        depth: int, max_depth: int) -> None:
        """Recursively format an element tree to text lines."""
        if depth > max_depth:
            return
        prefix = "  " * indent
        name = elem.name or "(无名称)"
        ctype = elem.control_type or elem.role or "unknown"
        enabled = "✓" if elem.is_enabled else "✗"
        checked = " ☑" if elem.is_checked else ""
        lines.append(f"{prefix}[{enabled}{checked}] {ctype}: {name[:80]}")
        if elem.value:
            lines.append(f"{prefix}    值: {elem.value[:100]}")
        for child in elem.children:
            self._format_element(child, lines, indent + 1, depth + 1, max_depth)

    def get_window_by_title(self, title: str) -> WindowInfo | None:
        """Find a window by title substring."""
        windows = self._automator.get_all_windows() if self._automator else []
        for win in windows:
            if title.lower() in win.title.lower():
                return win
        return None
