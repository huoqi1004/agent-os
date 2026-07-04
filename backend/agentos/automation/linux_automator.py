"""Linux UI Automation implementation using pyatspi + pyautogui."""

from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agentos.automation.base import BaseAutomator, BaseInput
from agentos.core.models import WindowInfo, ElementInfo

logger = logging.getLogger(__name__)

try:
    import pyatspi
except ImportError:
    pyatspi = None


@dataclass
class _ATSPIElement:
    """Wrapper around an AT-SPI accessible object."""
    obj: object
    name: str = ""
    role: str = ""
    state: str = ""
    children: list[_ATSPIElement] = field(default_factory=list)
    platform_data: dict = field(default_factory=dict)


class LinuxAutomator(BaseAutomator):
    """Linux UI Automation via AT-SPI (pyatspi2) + X11/Wayland tools."""

    def __init__(self) -> None:
        self._backend = "atspi"
        self._last_active: WindowInfo | None = None

    def _get_desktop(self) -> object | None:
        """Get the AT-SPI desktop root."""
        if pyatspi is None:
            logger.warning("pyatspi2 not installed; AT-SPI features disabled.")
            return None
        try:
            return pyatspi.Registry.getDesktop(0)
        except Exception:
            logger.exception("Failed to get AT-SPI desktop")
            return None

    def get_active_window(self) -> WindowInfo | None:
        try:
            # Try using xdotool (X11) or wmctrl
            result = subprocess.run(["xdotool", "getactivewindow", "getwindowname", "getwindowpid"],
                                    capture_output=True, text=True, timeout=3)
            if result.returncode == 0:
                lines = result.stdout.strip().split("\n")
                pid = int(lines[-1]) if lines[-1].isdigit() else 0
                title = lines[-2] if len(lines) >= 2 else ""
                return WindowInfo(title=title, class_name="", pid=pid)
        except FileNotFoundError:
            logger.debug("xdotool not found; active window detection limited.")
        except Exception:
            logger.exception("get_active_window failed")
        return None

    def get_all_windows(self) -> list[WindowInfo]:
        results = []
        try:
            result = subprocess.run(["wmctrl", "-l", "-p"], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                for line in result.stdout.strip().split("\n"):
                    parts = line.split(None, 2)
                    if len(parts) >= 3:
                        results.append(WindowInfo(
                            title=parts[2],
                            class_name="",
                            pid=int(parts[1]) if parts[1].isdigit() else 0,
                        ))
        except FileNotFoundError:
            logger.debug("wmctrl not found; window enumeration limited.")
        except Exception:
            logger.exception("get_all_windows failed")
        return results

    def get_element_tree(self, window: WindowInfo | None = None) -> list[ElementInfo]:
        elements = []
        desktop = self._get_desktop()
        if desktop is None:
            return elements

        def _walk(node: object, depth: int = 0, max_depth: int = 4) -> _ATSPIElement | None:
            if depth > max_depth:
                return None
            try:
                elem = _ATSPIElement(obj=node)
                elem.name = node.name if node.name else ""
                elem.role = node.get_role_name() if hasattr(node, 'get_role_name') else ""
                if node.childCount > 0:
                    for i in range(min(node.childCount, 50)):  # cap
                        try:
                            child = _walk(node.getChildAtIndex(i), depth + 1, max_depth)
                            if child:
                                elem.children.append(child)
                        except Exception:
                            continue
                return elem
            except Exception:
                return None

        for i in range(desktop.childCount):
            try:
                node = desktop.getChildAtIndex(i)
                wrapped = _walk(node)
                if wrapped and wrapped.role:
                    elements.append(ElementInfo(
                        name=wrapped.name,
                        role=wrapped.role,
                        control_type=wrapped.role,
                        platform_data={"atspi_node": node},
                    ))
                    elements[-1].children = [
                        ElementInfo(name=c.name, role=c.role, control_type=c.role,
                                    platform_data={"atspi_node": c.obj})
                        for c in wrapped.children
                    ]
            except Exception:
                continue

        return elements

    def find_element(self, criteria: dict) -> ElementInfo | None:
        desktop = self._get_desktop()
        if desktop is None:
            return None

        name = criteria.get("name", "")
        role = criteria.get("role", "")

        def _search(node, depth: int = 0, max_depth: int = 4) -> ElementInfo | None:
            if depth > max_depth:
                return None
            try:
                n = node.name or ""
                r = node.get_role_name() if hasattr(node, 'get_role_name') else ""
                if name and name.lower() not in n.lower():
                    return None
                if role and role.lower() != r.lower():
                    return None
                return ElementInfo(name=n, role=r, control_type=r,
                                   platform_data={"atspi_node": node})
            except Exception:
                pass
            try:
                for i in range(node.childCount):
                    child = _search(node.getChildAtIndex(i), depth + 1, max_depth)
                    if child:
                        return child
            except Exception:
                pass
            return None

        for i in range(desktop.childCount):
            try:
                result = _search(desktop.getChildAtIndex(i))
                if result:
                    return result
            except Exception:
                continue
        return None

    def click_element(self, element: ElementInfo) -> bool:
        try:
            import pyautogui
            rect = element.rect
            if rect and rect != (0, 0, 0, 0):
                pyautogui.click(rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
                return True
        except Exception:
            logger.exception("click_element failed")
        return False

    def get_element_text(self, element: ElementInfo) -> str:
        return element.name or element.value

    def invoke_element(self, element: ElementInfo) -> bool:
        try:
            node = element.platform_data.get("atspi_node")
            if node and hasattr(node, 'doDefaultAction'):
                node.doDefaultAction()
                return True
        except Exception:
            logger.exception("invoke_element failed")
        return False

    def screenshot(self, region: tuple[int, int, int, int] | None = None) -> bytes | None:
        try:
            import pyautogui
            img = pyautogui.screenshot(region=region)
            import io
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            # Fallback: import (ImageMagick)
            try:
                cmd = ["import", "-window", "root", "png:-"]
                if region:
                    cmd = ["import", "-crop", f"{region[2]}x{region[3]}+{region[0]}+{region[1]}",
                           "-window", "root", "png:-"]
                result = subprocess.run(cmd, capture_output=True, timeout=5)
                return result.stdout if result.returncode == 0 else None
            except Exception:
                logger.exception("screenshot fallback failed")
                return None

    def list_apps(self) -> list[WindowInfo]:
        return self.get_all_windows()


class LinuxInput(BaseInput):
    """Linux input simulation via pyautogui + wtype/xdotool."""

    def type_text(self, text: str, interval: float = 0.02) -> None:
        """Type text. Uses clipboard paste for non-ASCII (CJK, emoji, etc.)."""
        try:
            if any(ord(c) > 127 for c in text):
                # pyautogui.write() only supports ASCII; use clipboard paste for CJK
                logger.info("Non-ASCII text detected, using clipboard paste")
                self.paste_text(text)
            else:
                import pyautogui
                pyautogui.write(text, interval=interval)
        except Exception:
            logger.exception("type_text failed")

    def paste_text(self, text: str) -> None:
        try:
            # Try xclip first
            subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode(),
                           check=False, timeout=3)
            time.sleep(0.1)
            import pyautogui
            pyautogui.hotkey('ctrl', 'v')
        except Exception:
            # Fallback: wtype
            try:
                subprocess.run(["wtype", text], check=False, timeout=3)
            except Exception:
                logger.exception("paste_text failed")

    def press_keys(self, *keys: str) -> None:
        try:
            import pyautogui
            pyautogui.hotkey(*keys)
        except Exception:
            logger.exception("press_keys failed")

    def click_at(self, x: int, y: int) -> None:
        try:
            import pyautogui
            pyautogui.click(x, y)
        except Exception:
            logger.exception("click_at failed")

    def move_to(self, x: int, y: int) -> None:
        try:
            import pyautogui
            pyautogui.moveTo(x, y)
        except Exception:
            logger.exception("move_to failed")
