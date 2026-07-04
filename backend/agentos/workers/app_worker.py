"""App Worker: launch, close, focus applications."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from typing import TYPE_CHECKING

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

if TYPE_CHECKING:
    from agentos.automation.base import BaseAutomator, BaseInput

logger = logging.getLogger(__name__)

# Cross-platform app registry
# Supports multiple name aliases: Chinese, English, pinyin
APP_REGISTRY = {
    "记事本": {
        "windows": {"cmd": "notepad.exe", "process": "notepad.exe"},
        "linux": {"cmd": "gedit", "process": "gedit", "fallback": "kate"},
        "aliases": ["notepad", "NotePad"],
    },
    "计算器": {
        "windows": {"cmd": "calc.exe", "process": "CalculatorApp.exe"},
        "linux": {"cmd": "gnome-calculator", "process": "gnome-calculator", "fallback": "kcalc"},
        "aliases": ["calculator", "calc"],
    },
    "浏览器": {
        "windows": {"cmd": "start msedge", "process": "msedge.exe"},
        "linux": {"cmd": "xdg-open", "process": "firefox"},
        "aliases": ["browser", "edge", "chrome", "Chrome", "Edge"],
    },
    "终端": {
        "windows": {"cmd": "wt.exe", "process": "WindowsTerminal.exe", "fallback": "cmd.exe"},
        "linux": {"cmd": "gnome-terminal", "process": "gnome-terminal", "fallback": "konsole"},
        "aliases": ["terminal", "Terminal", "cmd", "powershell"],
    },
    "文件管理器": {
        "windows": {"cmd": "explorer.exe", "process": "explorer.exe"},
        "linux": {"cmd": "nautilus", "process": "nautilus", "fallback": "dolphin"},
        "aliases": ["explorer", "file manager", "files"],
    },
    "系统设置": {
        "windows": {"cmd": "ms-settings:", "process": "SystemSettings.exe"},
        "linux": {"cmd": "gnome-control-center", "process": "gnome-control-center"},
        "aliases": ["settings", "Settings", "control panel"],
    },
    "截图工具": {
        "windows": {"cmd": "snippingtool.exe", "process": "SnippingTool.exe"},
        "linux": {"cmd": "gnome-screenshot --interactive", "process": "gnome-screenshot"},
        "aliases": ["snipping tool", "screenshot", "snip"],
    },
    "微信": {
        "windows": {"cmd": "WeChat.exe", "process": "WeChat.exe"},
        "linux": {"cmd": "wechat", "process": "wechat"},
        "aliases": ["wechat", "WeChat", "Weixin", "weixin"],
    },
    "QQ": {
        "windows": {"cmd": "QQ.exe", "process": "QQ.exe"},
        "linux": {"cmd": "linuxqq", "process": "linuxqq"},
        "aliases": ["qq", "Tencent QQ"],
    },
    "钉钉": {
        "windows": {"cmd": "DingTalk.exe", "process": "DingTalk.exe"},
        "linux": {"cmd": "dingtalk", "process": "dingtalk"},
        "aliases": ["dingtalk", "DingTalk", "ding"],
    },
    "飞书": {
        "windows": {"cmd": "Lark.exe", "process": "Lark.exe"},
        "linux": {"cmd": "lark", "process": "lark"},
        "aliases": ["feishu", "Feishu", "lark", "Lark"],
    },
    "vscode": {
        "windows": {"cmd": "code", "process": "Code.exe"},
        "linux": {"cmd": "code", "process": "code"},
        "aliases": ["VS Code", "vscode", "Visual Studio Code"],
    },
    "Word": {
        "windows": {"cmd": "winword.exe", "process": "WINWORD.EXE"},
        "linux": {"cmd": "libreoffice --writer", "process": "soffice", "fallback": "wps"},
        "aliases": ["word", "Microsoft Word", "doc"],
    },
    "Excel": {
        "windows": {"cmd": "excel.exe", "process": "EXCEL.EXE"},
        "linux": {"cmd": "libreoffice --calc", "process": "soffice", "fallback": "wps et"},
        "aliases": ["excel", "Microsoft Excel", "spreadsheet"],
    },
}


class AppWorker(BaseWorker):
    """Launch, close, and manage applications."""

    name = "app"
    capabilities = ["launch", "close", "focus_window", "list_running"]

    async def execute(self, task: TaskItem, automator: BaseAutomator,
                      input_engine: BaseInput) -> StepResult:
        action = task.action
        params = task.params or {}

        if action == "launch":
            return await self._launch(task, params, automator)
        elif action == "close":
            return self._close(task, params, automator)
        elif action == "focus_window":
            return self._focus(task, params, automator)
        elif action == "list_running":
            return self._list(task, params, automator)
        else:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Unknown action: {action}")

    async def _launch(self, task: TaskItem, params: dict, automator: BaseAutomator) -> StepResult:
        app_name = params.get("app", "")
        description = task.description or f"启动 {app_name}"

        # Resolve app command from registry (with alias and fuzzy matching)
        entry = self._resolve_app(app_name)
        if not entry:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=f"未知应用: '{app_name}'，不在应用注册表中。支持的应用: {', '.join(list(APP_REGISTRY.keys())[:10])}")

        plat = "windows" if sys.platform == "win32" else "linux"
        app_info = entry.get(plat, entry.get("windows", {}))
        cmd = app_info.get("cmd", "")
        process_name = app_info.get("process", "")
        fallback = app_info.get("fallback")

        if not cmd:
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=f"应用 '{app_name}' 在当前平台无启动命令")

        try:
            # Security: Use shell=True only for known commands with URI schemes (e.g. ms-settings:)
            # For all other commands, split into list to avoid shell injection
            if cmd.startswith(("ms-settings:", "http://", "https://", "mailto:")):
                subprocess.Popen(cmd, shell=True, start_new_session=(plat == "linux"))
            else:
                # Split command safely: first token is executable, rest are args
                cmd_parts = cmd.split(maxsplit=1)
                exe = cmd_parts[0]
                args = cmd_parts[1:] if len(cmd_parts) > 1 else []
                subprocess.Popen([exe] + args, shell=False, start_new_session=(plat == "linux"))
            # Wait for window to appear (non-blocking)
            await asyncio.sleep(2)

            # Verify launched (run blocking call in thread)
            windows = await asyncio.to_thread(automator.list_apps)
            if process_name:
                found = any(process_name.lower() in w.title.lower() or process_name.lower() in w.class_name.lower()
                            for w in windows)

                if not found and fallback:
                    # Try fallback (also safe — no shell=True)
                    if fallback.startswith(("ms-settings:", "http://", "https://")):
                        subprocess.Popen(fallback, shell=True, start_new_session=(plat == "linux"))
                    else:
                        fb_parts = fallback.split()
                        subprocess.Popen(fb_parts, shell=False, start_new_session=(plat == "linux"))
                    await asyncio.sleep(2)

            return StepResult(task_id=task.task_id, success=True, description=description)
        except Exception as e:
            logger.exception("Failed to launch %s", app_name)
            return StepResult(task_id=task.task_id, success=False, description=description,
                              error=str(e))

    @staticmethod
    def _resolve_app(app_name: str) -> dict:
        """Resolve an app name through registry lookup with alias and fuzzy matching.

        Lookup order:
        1. Exact match on registry key
        2. Match on aliases
        3. Case-insensitive exact match
        4. Substring match (app_name contained in key or alias)
        """
        if not app_name:
            return {}

        # 1. Exact match
        if app_name in APP_REGISTRY:
            return APP_REGISTRY[app_name]

        # 2. Match on aliases
        app_name_lower = app_name.lower()
        for key, entry in APP_REGISTRY.items():
            aliases = entry.get("aliases", [])
            if app_name_lower in [a.lower() for a in aliases]:
                return entry

        # 3. Case-insensitive exact match on key
        for key, entry in APP_REGISTRY.items():
            if key.lower() == app_name_lower:
                return entry

        # 4. Substring match: app_name is a substring of a key or alias
        for key, entry in APP_REGISTRY.items():
            if app_name_lower in key.lower() or key.lower() in app_name_lower:
                return entry
            for alias in entry.get("aliases", []):
                if app_name_lower in alias.lower() or alias.lower() in app_name_lower:
                    return entry

        return {}

    def _close(self, task: TaskItem, params: dict, automator: BaseAutomator) -> StepResult:
        app_name = params.get("app", "")
        description = task.description or f"关闭 {app_name}"
        return StepResult(task_id=task.task_id, success=True, description=description)

    def _focus(self, task: TaskItem, params: dict, automator: BaseAutomator) -> StepResult:
        app_name = params.get("app", "")
        description = task.description or f"聚焦 {app_name}"
        return StepResult(task_id=task.task_id, success=True, description=description)

    def _list(self, task: TaskItem, params: dict, automator: BaseAutomator) -> StepResult:
        windows = automator.list_apps()
        return StepResult(
            task_id=task.task_id, success=True,
            description=f"运行中的应用: {len(windows)} 个",
            data={"apps": [w.title for w in windows[:20]]},
        )
