"""Sensitive action confirmation dialog."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)


class ConfirmDialog(QDialog):
    """Sensitive action confirmation dialog.
    
    Features:
    - Always on top, cannot be covered by other windows
    - 30-second countdown auto-reject
    - "Don't ask again for this task" option
    """

    confirmed = Signal(str, bool)  # (task_id, skip_future_confirmations)

    def __init__(self, task_id: str = "", action: str = "",
                 target: str = "", detail: str = "") -> None:
        super().__init__()
        self._task_id = task_id
        self._countdown = 30
        self._setup_ui(action, target, detail)
        self._setup_window()
        self._start_countdown()

    def _setup_window(self) -> None:
        self.setWindowFlags(
            Qt.WindowType.Dialog |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.FramelessWindowHint
        )
        self.setWindowTitle("⚠️ 敏感操作确认")
        self.setFixedSize(420, 280)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {COLORS['bg_primary']};
                border: 2px solid {COLORS['warning']};
                border-radius: 10px;
            }}
        """)

    def _setup_ui(self, action: str, target: str, detail: str) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # Title
        title = QLabel("⚠️ 敏感操作确认")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {COLORS['warning']};")
        layout.addWidget(title)

        # Details
        info_box = QVBoxLayout()
        info_box.setSpacing(4)

        action_label = QLabel(f"<b>操作类型:</b> {action}")
        info_box.addWidget(action_label)

        if target:
            target_label = QLabel(f"<b>目标应用:</b> {target}")
            info_box.addWidget(target_label)

        if detail:
            detail_label = QLabel(f"<b>内容:</b> {detail}")
            detail_label.setWordWrap(True)
            info_box.addWidget(detail_label)

        layout.addLayout(info_box)

        # Warning
        warning = QLabel("该操作无法由程序自动撤销。")
        warning.setStyleSheet(f"color: {COLORS['text_secondary']};")
        layout.addWidget(warning)

        # Skip checkbox
        self.skip_check = QCheckBox("本次任务中不再对同类操作询问")
        layout.addWidget(self.skip_check)

        # Countdown
        self.countdown_label = QLabel(f"⏱ 30 秒后自动拒绝")
        self.countdown_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        layout.addWidget(self.countdown_label)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.deny_btn = QPushButton("❌ 跳过")
        self.deny_btn.setFixedSize(100, 40)
        self.deny_btn.clicked.connect(self._on_deny)
        btn_layout.addWidget(self.deny_btn)

        self.confirm_btn = QPushButton("✅ 确认执行")
        self.confirm_btn.setObjectName("primary")
        self.confirm_btn.setFixedSize(120, 40)
        self.confirm_btn.clicked.connect(self._on_confirm)
        btn_layout.addWidget(self.confirm_btn)
        layout.addLayout(btn_layout)

    def _start_countdown(self) -> None:
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)

    def _tick(self) -> None:
        self._countdown -= 1
        if self._countdown <= 0:
            self._timer.stop()
            self._on_deny()
        else:
            self.countdown_label.setText(f"⏱ {self._countdown} 秒后自动拒绝")

    def _on_confirm(self) -> None:
        self._timer.stop()
        skip = self.skip_check.isChecked()
        self.confirmed.emit(self._task_id, skip)
        self.accept()

    def _on_deny(self) -> None:
        self._timer.stop()
        # Don't emit confirmed signal for deny; rejected signal handles it
        self.reject()
