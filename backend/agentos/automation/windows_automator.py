"""Windows UI Automation implementation using uiautomation + pywinauto."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agentos.automation.base import BaseAutomator, BaseInput
from agentos.core.models import WindowInfo, ElementInfo

logger = logging.getLogger(__name__)


@dataclass
class _WinElement:
    """Wrapper around a pywinauto element."""
    ctrl: object
    name: str = ""
    control_type: str = ""
    class_name: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    is_enabled: bool = True
    is_checked: bool = False
    value: str = ""
    children: list[_WinElement] = field(default_factory=list)
    platform_data: dict = field(default_factory=dict)

    def get_children(self) -> list[_WinElement]:
        """Recursively get child elements up to max_depth."""
        children = []
        try:
            child_count = self.ctrl.ControlCount if hasattr(self.ctrl, 'ControlCount') else 0
            for i in range(min(child_count, 100)):  # cap to prevent explosion
                try:
                    child_ctrl = self.ctrl.Control(i) if hasattr(self.ctrl, 'Control') else None
                    if child_ctrl is None:
                        break
                    child_elem = _WinElement(ctrl=child_ctrl)
                    child_elem.name = child_ctrl.Name if hasattr(child_ctrl, 'Name') else ""
                    child_elem.control_type = child_ctrl.ControlTypeName if hasattr(child_ctrl, 'ControlTypeName') else ""
                    child_elem.class_name = child_ctrl.ClassName if hasattr(child_ctrl, 'ClassName') else ""
                    child_elem.is_enabled = child_ctrl.IsEnabled if hasattr(child_ctrl, 'IsEnabled') else True
                    child_elem.is_checked = child_ctrl.IsChecked if hasattr(child_ctrl, 'IsChecked') else False
                    child_elem.value = child_ctrl.Value if hasattr(child_ctrl, 'Value') else ""
                    try:
                        rect = child_ctrl.Rect() if callable(getattr(child_ctrl, 'Rect', None)) else None
                        if rect:
                            child_elem.rect = (rect.left, rect.top, rect.width, rect.height)
                    except Exception:
                        pass
                    children.append(child_elem)
                except Exception:
                    continue
        except Exception:
            logger.exception("Failed to enumerate children")
        return children


class WindowsAutomator(BaseAutomator):
    """Windows UI Automation via pywinauto + UIA."""

    def __init__(self) -> None:
        self._backend = "uia"  # prefer UIA backend
        self._last_active: WindowInfo | None = None

    def get_active_window(self) -> WindowInfo | None:
        try:
            import pywinauto
            app = pywinauto.application.Application(backend=self._backend).connect(timeout=2)
            top = app.top_window()
            if not top:
                return None
            try:
                rect = top.rectangle()
                r = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
            except Exception:
                r = (0, 0, 800, 600)
            info = WindowInfo(
                title=top.window_text() or top.title(),
                class_name=top.class_name() if hasattr(top, 'class_name') else "",
                pid=top.process_id() if hasattr(top, 'process_id') else 0,
                rect=r,
                is_visible=top.is_visible() if hasattr(top, 'is_visible') else True,
                is_minimized=top.is_minimized() if hasattr(top, 'is_minimized') else False,
                platform_data={"backend": self._backend},
            )
            self._last_active = info
            return info
        except Exception:
            logger.exception("get_active_window failed")
            return None

    def get_all_windows(self) -> list[WindowInfo]:
        results = []
        try:
            import pywinauto
            desktop = pywinauto.Desktop(backend=self._backend)
            for win in desktop.windows():
                try:
                    if not win.is_visible() or not win.is_enabled():
                        continue
                    title = win.window_text()
                    if not title:
                        continue
                    r = win.rectangle()
                    rect = (r.left, r.top, r.right - r.left, r.bottom - r.top)
                    results.append(WindowInfo(
                        title=title,
                        class_name=win.class_name_if_exist(),
                        pid=win.process_id(),
                        rect=rect,
                        platform_data={"hwnd": win.handle},
                    ))
                except Exception:
                    continue
        except Exception:
            logger.exception("get_all_windows failed")
        return results

    def get_element_tree(self, window: WindowInfo | None = None) -> list[ElementInfo]:
        elements = []
        try:
            import pywinauto
            if window:
                app = pywinauto.application.Application(backend=self._backend).connect(
                    process=window.pid, timeout=2
                )
                top = app.window(handle=window.platform_data.get("hwnd"))
            else:
                top = pywinauto.application.Application(backend=self._backend).connect(timeout=2).top_window()

            if not top:
                return elements

            root = _WinElement(ctrl=top)
            root.name = top.window_text() or top.title()
            root.control_type = "Window"

            def _to_element_info(w: _WinElement, parent=None) -> ElementInfo:
                info = ElementInfo(
                    name=w.name,
                    role=w.control_type,
                    control_type=w.control_type,
                    is_enabled=w.is_enabled,
                    is_checked=w.is_checked,
                    rect=w.rect,
                    parent=parent,
                    platform_data={"ctrl_ref": w.ctrl},
                )
                for child in w.get_children():
                    info.children.append(_to_element_info(child, parent=info))
                return info

            elements.append(_to_element_info(root))
        except Exception:
            logger.exception("get_element_tree failed")
        return elements

    def find_element(self, criteria: dict) -> ElementInfo | None:
        try:
            import pywinauto
            app = pywinauto.application.Application(backend=self._backend).connect(timeout=2)
            top = app.top_window()

            name = criteria.get("name", "")
            control_type = criteria.get("control_type", "")
            class_name = criteria.get("class_name", "")

            # Build search kwargs
            search_kwargs = {}
            if name:
                search_kwargs["title_re"] = f".*{name}.*"
            if control_type:
                search_kwargs["control_type"] = control_type
            if class_name:
                search_kwargs["class_name"] = class_name

            ctrl = top.wrapper_object(**search_kwargs) if search_kwargs else top.wrapper_object()
            if not ctrl:
                return None

            w = _WinElement(ctrl=ctrl)
            w.name = ctrl.window_text() if hasattr(ctrl, 'window_text') else ""
            w.control_type = ctrl.control_type() if hasattr(ctrl, 'control_type') else ""
            return _to_element_info(w)
        except Exception:
            logger.exception("find_element failed with criteria=%s", criteria)
            return None

    def click_element(self, element: ElementInfo) -> bool:
        try:
            ctrl = element.platform_data.get("ctrl_ref")
            if ctrl:
                ctrl.click_input()
                return True
        except Exception:
            logger.exception("click_element failed")
        return False

    def get_element_text(self, element: ElementInfo) -> str:
        return element.value or element.name

    def invoke_element(self, element: ElementInfo) -> bool:
        try:
            ctrl = element.platform_data.get("ctrl_ref")
            if ctrl:
                ctrl.invoke()
                return True
        except Exception:
            logger.exception("invoke_element failed")
        return False

    def screenshot(self, region: tuple[int, int, int, int] | None = None) -> bytes | None:
        try:
            import pyautogui
            if region:
                img = pyautogui.screenshot(region=region)
            else:
                img = pyautogui.screenshot()
            import io
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            logger.exception("screenshot failed")
            return None

    def list_apps(self) -> list[WindowInfo]:
        return self.get_all_windows()


def _to_element_info(w: _WinElement, parent=None) -> ElementInfo:
    """Helper to convert _WinElement to ElementInfo."""
    info = ElementInfo(
        name=w.name,
        role=w.control_type,
        control_type=w.control_type,
        is_enabled=w.is_enabled,
        is_checked=w.is_checked,
        rect=w.rect,
        parent=parent,
        platform_data={"ctrl_ref": w.ctrl},
    )
    for child in w.get_children():
        info.children.append(_to_element_info(child, parent=info))
    return info


class WindowsInput(BaseInput):
    """Windows input simulation via pyautogui + pyperclip."""

    def type_text(self, text: str, interval: float = 0.02) -> None:
        """Type text. Uses clipboard paste for non-ASCII (CJK, emoji, etc.)."""
        try:
            # Check if text contains non-ASCII characters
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
        """Paste text via clipboard. Uses subprocess to avoid thread clipboard issues."""
        import subprocess
        import time

        # Use PowerShell to set clipboard (supports Unicode, works from any thread)
        try:
            # Escape single quotes for PowerShell
            escaped = text.replace("'", "''")
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -Value '{escaped}'"],
                capture_output=True, timeout=5,
            )
            time.sleep(0.2)
        except Exception:
            logger.exception("PowerShell Set-Clipboard failed")
            # Fallback: try pyperclip with retries
            for attempt in range(3):
                try:
                    import pyperclip
                    pyperclip.copy(text)
                    break
                except Exception:
                    time.sleep(0.15)
            else:
                logger.error("All clipboard methods failed; text not pasted")
                return

        # Send Ctrl+V to paste
        try:
            import pyautogui
            pyautogui.hotkey('ctrl', 'v')
        except Exception:
            logger.exception("Ctrl+V paste failed")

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
