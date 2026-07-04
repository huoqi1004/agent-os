"""System tray icon and menu."""

from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

logger = logging.getLogger(__name__)


class SystemTray:
    """System tray icon with context menu."""

    def __init__(self, parent: QWidget) -> None:
        self._tray = QSystemTrayIcon(parent)
        self._setup_icon()
        self._setup_menu(parent)
        self._tray.show()

    def _setup_icon(self) -> None:
        """Create a simple colored icon."""
        pix = QPixmap(32, 32)
        pix.fill()  # white
        # Draw a simple robot face
        from PySide6.QtGui import QColor, QPainter
        painter = QPainter(pix)
        painter.setBrush(QColor("#7c8cf8"))
        painter.drawRect(0, 0, 32, 32)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(7, 10, 6, 6)   # left eye
        painter.drawEllipse(19, 10, 6, 6)  # right eye
        painter.setPen(QColor("#ffffff"))
        painter.drawLine(10, 22, 22, 22)  # mouth
        painter.end()
        self._tray.setIcon(QIcon(pix))
        self._tray.setToolTip("Agent OS")

    def _setup_menu(self, parent: QWidget) -> None:
        menu = QMenu(parent)

        self.status_action = QAction("🟢 Agent OS 运行中")
        self.status_action.setEnabled(False)
        menu.addAction(self.status_action)
        menu.addSeparator()

        self.show_action = QAction("📤 显示面板")
        menu.addAction(self.show_action)

        self.voice_action = QAction("🎤 开始录音")
        menu.addAction(self.voice_action)
        menu.addSeparator()

        self.config_action = QAction("⚙ 设置...")
        menu.addAction(self.config_action)

        self.history_action = QAction("📋 历史...")
        menu.addAction(self.history_action)

        self.skills_action = QAction("🧩 技能管理...")
        menu.addAction(self.skills_action)
        menu.addSeparator()

        self.quit_action = QAction("🚪 退出")
        menu.addAction(self.quit_action)

        self._tray.setContextMenu(menu)

    def set_status(self, status: str, color: str = "green") -> None:
        """Update tray status.
        status: human-readable text
        color: 'green' (idle), 'blue' (executing), 'yellow' (confirming), 'red' (error)
        """
        icons = {"green": "🟢", "blue": "🔵", "yellow": "🟡", "red": "🔴"}
        icon = icons.get(color, "🟢")
        self.status_action.setText(f"{icon} {status}")

    def on_show(self, callback: Callable) -> None:
        self.show_action.triggered.connect(callback)

    def on_voice(self, callback: Callable) -> None:
        self.voice_action.triggered.connect(callback)

    def on_config(self, callback: Callable) -> None:
        self.config_action.triggered.connect(callback)

    def on_history(self, callback: Callable) -> None:
        self.history_action.triggered.connect(callback)

    def on_skills(self, callback: Callable) -> None:
        self.skills_action.triggered.connect(callback)

    def on_quit(self, callback: Callable) -> None:
        self.quit_action.triggered.connect(callback)

    def show_message(self, title: str, message: str) -> None:
        self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 3000)
