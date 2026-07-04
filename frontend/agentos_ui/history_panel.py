"""History panel: view past task execution records."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QTextEdit, QVBoxLayout, QWidget,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)


class TaskCard(QFrame):
    """A collapsible task card showing a completed/failed task."""

    def __init__(self, task_data: dict) -> None:
        super().__init__()
        self._setup_ui(task_data)

    def _setup_ui(self, data: dict) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)

        # Header
        header = QHBoxLayout()
        cmd = data.get("user_command", "") or data.get("text", "")
        status = data.get("status", "")
        success = data.get("success", False)

        icon = "✅" if success else "❌"
        title = QLabel(f"{icon} {cmd[:60]}")
        title.setStyleSheet("font-weight: bold;")
        header.addWidget(title)
        header.addStretch()

        timestamp = data.get("timestamp", "") or data.get("completed_at", "")
        time_label = QLabel(str(timestamp)[:19])
        time_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        header.addWidget(time_label)
        layout.addLayout(header)

        # Steps (if available)
        steps = data.get("steps", [])
        if steps:
            for step in steps:
                step_icon = "✅" if step.get("success") else "❌"
                step_text = step.get("description", step.get("action", ""))
                step_time = step.get("duration_ms", 0)
                step_label = QLabel(f"  {step_icon} {step_text[:50]}  ({step_time / 1000:.1f}s)")
                step_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
                layout.addWidget(step_label)


class HistoryPanel(QWidget):
    """History panel showing past task records."""

    refresh_requested = Signal()
    clear_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("📋 任务历史")
        self.resize(600, 700)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Search bar
        search_layout = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("🔍 搜索历史...")
        self.search_input.textChanged.connect(self._on_search)
        search_layout.addWidget(self.search_input)
        layout.addLayout(search_layout)

        # Scroll area for task cards
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        scroll_content = QWidget()
        self.cards_layout = QVBoxLayout(scroll_content)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.addStretch()
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)

        # Bottom buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.clicked.connect(self._on_refresh)
        btn_layout.addWidget(self.refresh_btn)

        self.clear_btn = QPushButton("🗑 清除历史")
        self.clear_btn.setObjectName("danger")
        self.clear_btn.clicked.connect(self._on_clear)
        btn_layout.addWidget(self.clear_btn)

        layout.addLayout(btn_layout)

    def load_history(self, episodes: list[dict]) -> None:
        """Load episode records into the panel."""
        # Clear existing
        while self.cards_layout.count() > 1:
            item = self.cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Add new cards
        for ep in episodes:
            card = TaskCard(ep)
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)

    def _on_search(self, text: str) -> None:
        """Filter cards by search text."""
        text_lower = text.lower().strip()
        for i in range(self.cards_layout.count() - 1):
            item = self.cards_layout.itemAt(i)
            if item and item.widget():
                card = item.widget()
                if not text_lower:
                    card.setVisible(True)
                else:
                    # Search in card's command label and result label
                    cmd_text = ""
                    result_text = ""
                    for child in card.findChildren(type(card)):
                        if hasattr(child, 'text') and callable(child.text):
                            t = child.text()
                            if t:
                                cmd_text += t + " "
                    all_text = (cmd_text + " " + result_text).lower()
                    card.setVisible(text_lower in all_text)

    def _on_refresh(self) -> None:
        """Refresh history from backend."""
        # Trigger refresh signal for main controller
        self.refresh_requested.emit()

    def _on_clear(self) -> None:
        """Clear all history."""
        self.clear_requested.emit()
