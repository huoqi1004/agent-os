"""Agent conversation page for the unified Agent OS frontend.

ChatPage is the main conversation surface between the user and the agent:

- Top: a large text input (QTextEdit, ~3 rows) with Send and Clear buttons.
  Ctrl+Enter submits the command.
- Middle: a scrollable conversation flow rendered as cards:
    * User messages (right-aligned, accent-colored bubbles)
    * Agent responses: task plans, per-step update cards (icon / description /
      status / duration), and completion summaries (left-aligned)
- Bottom: a status bar showing the current runtime state
  (就绪 / 规划中 / 执行中 / 已暂停 / 已完成 / 错误 / 已取消)
  together with Pause/Resume and Cancel control buttons.

The page exposes ``command_submitted = Signal(str)`` (fired on send) and
``control_requested = Signal(str)`` (fired on pause/resume/cancel). The host
window is expected to wire these to the WSClient, and to connect the
WSClient's real-time signals to the ``on_*`` slots defined below.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QTextEdit,
    QVBoxLayout, QWidget,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)


# ── Display maps ───────────────────────────────────────────────────────────

# Worker name -> emoji icon used on step cards.
WORKER_ICONS: dict[str, str] = {
    "finance": "💰",
    "content": "✍️",
    "freelance": "💼",
    "browser": "🌐",
    "system": "⚙️",
    "voice": "🎤",
    "memory": "🧠",
    "automation": "🤖",
    "planner": "🧠",
    "executor": "⚡",
    "reviewer": "🔍",
    "coordinator": "🎯",
    "code": "💻",
    "vibe_coding": "🚀",
}

# Step status -> icon / color / label.
STATUS_ICON: dict[str, str] = {
    "pending": "○",
    "running": "◌",
    "done": "✓",
    "failed": "✕",
}
STATUS_COLOR: dict[str, str] = {
    "pending": COLORS["text_secondary"],
    "running": COLORS["warning"],
    "done": COLORS["success"],
    "failed": COLORS["error"],
}
STATUS_LABEL: dict[str, str] = {
    "pending": "待执行",
    "running": "执行中",
    "done": "已完成",
    "failed": "失败",
}

# Runtime state -> human readable label + accent color.
STATE_DISPLAY: dict[str, tuple[str, str]] = {
    "idle": ("就绪", COLORS["text_secondary"]),
    "planning": ("规划中", COLORS["accent"]),
    "executing": ("执行中", COLORS["warning"]),
    "paused": ("已暂停", COLORS["warning"]),
    "completed": ("已完成", COLORS["success"]),
    "error": ("错误", COLORS["error"]),
    "cancelled": ("已取消", COLORS["text_secondary"]),
}


def _worker_icon(worker: str) -> str:
    """Return an emoji icon for a worker name (case-insensitive fallback)."""
    if not worker:
        return "⚡"
    return WORKER_ICONS.get(worker) or WORKER_ICONS.get(worker.lower(), "⚡")


# ── Card widgets ───────────────────────────────────────────────────────────

class _InputEdit(QTextEdit):
    """QTextEdit that submits on Ctrl+Enter / Ctrl+Return."""

    submit_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt naming)
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
            mods & Qt.KeyboardModifier.ControlModifier
        ):
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


class UserBubble(QFrame):
    """A right-aligned user message bubble."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self._build(text)

    def _build(self, text: str) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 6, 12, 6)
        outer.addStretch(1)

        bubble = QFrame()
        bubble.setObjectName("userBubble")
        bubble.setStyleSheet(
            f"background-color: {COLORS['accent']};"
            f"border-radius: 12px;"
            f"padding: 8px 12px;"
        )
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(10, 6, 10, 6)
        bl.setSpacing(2)

        role = QLabel("你")
        role.setStyleSheet("color: rgba(255,255,255,0.7); font-size: 11px;")
        body = QLabel(text)
        body.setWordWrap(True)
        body.setStyleSheet("color: #ffffff; font-size: 13px;")
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(role)
        bl.addWidget(body)
        outer.addWidget(bubble, 0, Qt.AlignmentFlag.AlignRight)

        # Limit bubble width so it wraps instead of stretching full width.
        bubble.setMaximumWidth(520)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class StepRow(QFrame):
    """A single updatable step row inside a task plan card.

    Status transitions: pending -> running -> done/failed.
    """

    def __init__(self, task: dict) -> None:
        super().__init__()
        self._task = task
        self._status = "pending"
        self._duration_ms = 0
        self._build()

    # ── layout ──
    def _build(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(8)

        self.icon_label = QLabel(STATUS_ICON["pending"])
        self.icon_label.setFixedWidth(20)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        worker = self._task.get("worker", "")
        action = self._task.get("action", "")
        desc = self._task.get("description", "") or action or worker
        head = f"{_worker_icon(worker)}  {desc}"
        if worker:
            head += f"   ·  {worker}"
        self.desc_label = QLabel(head)
        self.desc_label.setWordWrap(True)
        self.desc_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.status_label = QLabel(STATUS_LABEL["pending"])
        self.status_label.setFixedWidth(56)
        self.status_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        self.duration_label = QLabel("")
        self.duration_label.setFixedWidth(52)
        self.duration_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.duration_label.setStyleSheet(f"color: {COLORS['text_secondary']};")

        lay.addWidget(self.icon_label)
        lay.addWidget(self.desc_label, 1)
        lay.addWidget(self.status_label)
        lay.addWidget(self.duration_label)
        self._apply_style()

    def _apply_style(self) -> None:
        color = STATUS_COLOR.get(self._status, COLORS["text_secondary"])
        self.setStyleSheet(
            f"StepRow {{ background-color: {COLORS['bg_input']};"
            f" border-radius: 4px; border-left: 3px solid {color};"
            f" margin: 1px 0; }}"
        )
        self.icon_label.setStyleSheet(
            f"color: {color}; font-size: 14px; font-weight: bold;"
        )
        self.status_label.setStyleSheet(
            f"color: {color}; font-size: 11px; font-weight: bold;"
        )

    # ── public API ──
    def set_status(self, status: str) -> None:
        self._status = status
        self.icon_label.setText(STATUS_ICON.get(status, "○"))
        self.status_label.setText(STATUS_LABEL.get(status, status))
        self._apply_style()

    def set_running(self) -> None:
        self.set_status("running")

    def set_done(self, duration_ms: int = 0, failed: bool = False,
                 result_text: str = "", error: str = "") -> None:
        if duration_ms:
            self._duration_ms = duration_ms
            self.duration_label.setText(f"{duration_ms / 1000:.1f}s")
        self.set_status("failed" if failed else "done")

        # Show result text or error inline
        display_text = ""
        if failed and error:
            display_text = f"  ⚠ {error[:200]}"
        elif result_text:
            # Truncate for inline display
            display = result_text[:300] + ("..." if len(result_text) > 300 else "")
            display_text = f"\n  📝 {display}"
        if display_text:
            current = self.desc_label.text()
            if "📝" not in current and "⚠" not in current:
                self.desc_label.setText(current + display_text)

    @property
    def task_id(self) -> str:
        return str(self._task.get("task_id", ""))


class PlanCard(QFrame):
    """Agent message card showing a task plan + its step rows."""

    def __init__(self, plan: dict) -> None:
        super().__init__()
        self.step_rows: dict[str, StepRow] = {}
        self._build(plan)

    def _build(self, plan: dict) -> None:
        self.setStyleSheet(
            f"PlanCard {{ background-color: {COLORS['bg_secondary']};"
            f" border: 1px solid {COLORS['border']};"
            f" border-radius: 8px; }}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        # Header
        header = QHBoxLayout()
        icon = QLabel("🧭")
        icon.setStyleSheet("font-size: 16px;")
        header.addWidget(icon)
        intent = plan.get("intent", "任务计划")
        title = QLabel(f"计划：{intent}")
        title.setStyleSheet(
            f"color: {COLORS['accent']}; font-size: 14px; font-weight: bold;"
        )
        title.setWordWrap(True)
        header.addWidget(title, 1)
        conf = plan.get("confidence")
        if conf is not None:
            try:
                pct = f"{float(conf) * 100:.0f}%" if float(conf) <= 1 else f"{conf}"
            except (TypeError, ValueError):
                pct = str(conf)
            chip = QLabel(f"置信度 {pct}")
            chip.setStyleSheet(
                f"background-color: {COLORS['bg_input']};"
                f" color: {COLORS['text_secondary']};"
                f" border-radius: 8px; padding: 2px 8px; font-size: 11px;"
            )
            header.addWidget(chip)
        lay.addLayout(header)

        # Reasoning
        reasoning = plan.get("reasoning", "")
        if reasoning:
            r = QLabel(reasoning)
            r.setWordWrap(True)
            r.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            r.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
            lay.addWidget(r)

        # Steps
        tasks = plan.get("tasks", []) or []
        if tasks:
            sub = QLabel(f"📋 共 {len(tasks)} 个步骤")
            sub.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
            lay.addWidget(sub)
            for task in tasks:
                row = StepRow(task)
                self.step_rows[str(task.get("task_id", ""))] = row
                lay.addWidget(row)
        else:
            empty = QLabel("（暂无具体步骤）")
            empty.setStyleSheet(f"color: {COLORS['text_secondary']};")
            lay.addWidget(empty)


class CompleteCard(QFrame):
    """Card displayed when a task is complete (success or needs clarification)."""

    def __init__(self, data: dict) -> None:
        super().__init__()
        self._build(data)

    def _build(self, data: dict) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(4)

        result = data.get("result", data) if isinstance(data, dict) else data
        if isinstance(result, dict):
            status = result.get("status", "completed")
            steps_completed = result.get("completed_steps")
            total_steps = result.get("total_steps")
            summary = result.get("summary") or result.get("message") or ""
            question = result.get("question", "")
            steps = result.get("steps", [])

            # Status line
            if status == "needs_clarification":
                title = "❓ 需要补充信息"
                self.setStyleSheet(
                    f"CompleteCard {{ background-color: {COLORS['bg_secondary']};"
                    f" border: 1px solid {COLORS['border']};"
                    f" border-left: 4px solid #ff9800; border-radius: 8px; }}"
                )
            else:
                title = "✅ 任务完成"
                self.setStyleSheet(
                    f"CompleteCard {{ background-color: {COLORS['bg_secondary']};"
                    f" border: 1px solid {COLORS['border']};"
                    f" border-left: 4px solid {COLORS.get('success', '#4caf50')};"
                    f" border-radius: 8px; }}"
                )
            lbl_title = QLabel(title)
            lbl_title.setStyleSheet(
                f"color: {COLORS['text_primary']}; font-weight: 600; font-size: 13px;"
            )
            lay.addWidget(lbl_title)

            # Steps count
            if total_steps is not None:
                count_text = f"完成步骤：{steps_completed}/{total_steps}"
                lbl_count = QLabel(count_text)
                lbl_count.setStyleSheet(
                    f"color: {COLORS['text_secondary']}; font-size: 12px;"
                )
                lay.addWidget(lbl_count)

            # Summary
            if summary:
                lbl_sum = QLabel(str(summary))
                lbl_sum.setWordWrap(True)
                lbl_sum.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
                lbl_sum.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 12px;")
                lay.addWidget(lbl_sum)

            # Clarification question
            if question:
                lbl_q = QLabel(f"💬 {question}")
                lbl_q.setWordWrap(True)
                lbl_q.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
                lbl_q.setStyleSheet(
                    f"color: #ff9800; font-size: 13px; padding: 4px 0;"
                )
                lay.addWidget(lbl_q)

            # Step results
            if steps:
                for step in steps:
                    desc = step.get("description", "")
                    success = step.get("success", False)
                    text = step.get("text", "")
                    error = step.get("error", "")

                    icon = "✅" if success else "❌"
                    parts = [f"{icon} {desc}"]
                    if text:
                        # Truncate long text for display
                        display = text[:500] + ("..." if len(text) > 500 else "")
                        parts.append(display)
                    if error:
                        parts.append(f"错误: {error}")

                    lbl_step = QLabel("\n".join(parts))
                    lbl_step.setWordWrap(True)
                    lbl_step.setTextInteractionFlags(
                        Qt.TextInteractionFlag.TextSelectableByMouse
                    )
                    lbl_step.setStyleSheet(
                        f"color: {COLORS['text_primary']}; font-size: 12px;"
                        f" background: {COLORS.get('bg_input', '#2a2a3e')};"
                        f" padding: 6px; border-radius: 4px; margin-top: 4px;"
                    )
                    lay.addWidget(lbl_step)


class _AgentTextCard(QFrame):
    """A generic left-aligned agent text card (used for plain text / errors)."""

    def __init__(self, text: str, icon: str = "🤖", accent: str | None = None) -> None:
        super().__init__()
        self._build(text, icon, accent)

    def _build(self, text: str, icon: str, accent: str | None) -> None:
        accent = accent or COLORS["accent"]
        self.setStyleSheet(
            f"_AgentTextCard {{ background-color: {COLORS['bg_secondary']};"
            f" border: 1px solid {COLORS['border']};"
            f" border-left: 4px solid {accent}; border-radius: 8px; }}"
        )
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(8)

        ic = QLabel(icon)
        ic.setStyleSheet("font-size: 16px;")
        ic.setAlignment(Qt.AlignmentFlag.AlignTop)
        outer.addWidget(ic)

        body = QLabel(text)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 13px;")
        outer.addWidget(body, 1)
        self.setMaximumWidth(640)


# ── Main page ──────────────────────────────────────────────────────────────

class ChatPage(QWidget):
    """The main agent conversation page."""

    # Fired when the user submits a command (Enter / button / Ctrl+Enter).
    command_submitted = Signal(str)
    # Fired with "pause", "resume" or "cancel".
    control_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        # Internal conversation log:
        #   {role, content, type, data}
        self._messages: list[dict[str, Any]] = []
        # task_id -> StepRow for live updates across plan / standalone steps.
        self._step_rows: dict[str, StepRow] = {}
        self._current_state = "idle"
        self._build_ui()

    # ── UI construction ─────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Conversation (middle) ──
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        scroll_content = QWidget()
        scroll_content.setObjectName("conversationRoot")
        scroll_content.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        self.flow_layout = QVBoxLayout(scroll_content)
        self.flow_layout.setContentsMargins(16, 16, 16, 16)
        self.flow_layout.setSpacing(10)
        self.flow_layout.addStretch(1)
        self.scroll.setWidget(scroll_content)
        root.addWidget(self.scroll, 1)

        # ── Input (top of bottom area) ──
        input_frame = QFrame()
        input_frame.setObjectName("inputFrame")
        input_frame.setStyleSheet(
            f"QFrame#inputFrame {{ background-color: {COLORS['bg_secondary']};"
            f" border-top: 1px solid {COLORS['border']}; }}"
        )
        input_lay = QVBoxLayout(input_frame)
        input_lay.setContentsMargins(16, 10, 16, 10)
        input_lay.setSpacing(8)

        self.input_edit = _InputEdit()
        self.input_edit.setPlaceholderText(
            "输入指令…  (Ctrl+Enter 发送)"
        )
        self.input_edit.setFixedHeight(78)  # ~3 rows
        self.input_edit.submit_requested.connect(self._on_send)
        input_lay.addWidget(self.input_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.clear_btn = _make_button("清空", flat=True)
        self.clear_btn.clicked.connect(self._on_clear_input)
        btn_row.addWidget(self.clear_btn)

        self.send_btn = _make_button("发送", primary=True)
        self.send_btn.clicked.connect(self._on_send)
        self.send_btn.setStyleSheet(
            f"QPushButton {{ background-color: {COLORS['accent']}; color: white;"
            f" border: none; border-radius: 6px; padding: 6px 22px;"
            f" min-height: 28px; font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: #9098ff; }}"
        )
        btn_row.addWidget(self.send_btn)
        input_lay.addLayout(btn_row)
        root.addWidget(input_frame)

        # ── Status bar (bottom) ──
        self._build_status_bar(root)

    def _build_status_bar(self, parent_layout: QVBoxLayout) -> None:
        bar = QFrame()
        bar.setObjectName("statusBar")
        bar.setStyleSheet(
            f"QFrame#statusBar {{ background-color: {COLORS['bg_secondary']};"
            f" border-top: 1px solid {COLORS['border']}; }}"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 6, 16, 6)
        lay.setSpacing(8)

        self.state_dot = QLabel("●")
        self.state_dot.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px;")
        lay.addWidget(self.state_dot)

        self.state_label = QLabel("就绪")
        self.state_label.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-weight: bold;"
        )
        lay.addWidget(self.state_label)
        lay.addStretch(1)

        self.pause_btn = _make_button("暂停", flat=True)
        self.pause_btn.clicked.connect(lambda: self.control_requested.emit("pause"))
        lay.addWidget(self.pause_btn)

        self.cancel_btn = _make_button("取消", flat=True)
        self.cancel_btn.setStyleSheet(
            f"QPushButton {{ color: {COLORS['error']}; }}"
            f"QPushButton:hover {{ background-color: {COLORS['error']}; color: white;"
            f" border-color: {COLORS['error']}; }}"
        )
        self.cancel_btn.clicked.connect(lambda: self.control_requested.emit("cancel"))
        lay.addWidget(self.cancel_btn)
        parent_layout.addWidget(bar)

    # ── Internal message log helpers ───────────────────────────────────────
    def _append_message(self, message: dict) -> None:
        self._messages.append(message)

    def _add_widget(self, widget: QWidget, name: str) -> None:
        """Insert a widget above the trailing stretch and scroll to bottom."""
        self.flow_layout.insertWidget(self.flow_layout.count() - 1, widget)
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    # ── User actions ───────────────────────────────────────────────────────
    def _on_send(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        self._append_message(
            {"role": "user", "content": text, "type": "text", "data": {}}
        )
        bubble = UserBubble(text)
        self._add_widget(bubble, "user")
        self.input_edit.clear()
        self.command_submitted.emit(text)

    def _on_clear_input(self) -> None:
        self.input_edit.clear()
        self.input_edit.setFocus()

    # ── Public: clear conversation ─────────────────────────────────────────
    def clear_conversation(self) -> None:
        """Remove all rendered conversation cards and reset internal state."""
        while self.flow_layout.count() > 1:
            item = self.flow_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._messages.clear()
        self._step_rows.clear()
        self._set_state("idle")

    # ── WebSocket update slots ─────────────────────────────────────────────
    def on_task_plan(self, data: dict) -> None:
        """Render a task plan as an agent card with pending step rows."""
        self._append_message(
            {"role": "agent", "content": "", "type": "plan", "data": data}
        )
        card = PlanCard(data)
        # Register step rows for live updates.
        for tid, row in card.step_rows.items():
            self._step_rows[tid] = row
        self._add_widget(card, "plan")

    def on_step_update(self, data: dict) -> None:
        """Mark a step as running (creating a standalone card if needed)."""
        tid = str(data.get("task_id", ""))
        row = self._step_rows.get(tid)
        if row is None:
            # No plan was sent (or step not in plan): create a standalone card.
            card = PlanCard({
                "intent": data.get("description", "执行步骤"),
                "reasoning": "",
                "confidence": None,
                "tasks": [data],
            })
            row = card.step_rows.get(tid)
            if row is not None:
                self._step_rows[tid] = row
            self._add_widget(card, "plan")
        if row is not None:
            row.set_running()
            row.desc_label.setText(
                f"{_worker_icon(data.get('worker', ''))}  "
                f"{data.get('description', data.get('action', ''))}"
                + (f"   ·  {data.get('worker')}" if data.get("worker") else "")
            )
        self._append_message(
            {"role": "agent", "content": "", "type": "step", "data": data}
        )

    def on_step_complete(self, data: dict) -> None:
        """Finalise a step row with status + duration + result text."""
        tid = str(data.get("task_id", ""))
        success = bool(data.get("status", True))
        duration_ms = int(data.get("duration_ms", 0) or 0)
        result_text = str(data.get("result_text", "") or "")
        error = str(data.get("error", "") or "")
        row = self._step_rows.get(tid)
        if row is None:
            # Create a standalone row if we never saw a plan/update.
            card = PlanCard({
                "intent": data.get("description", "步骤结果"),
                "reasoning": "",
                "confidence": None,
                "tasks": [data],
            })
            row = card.step_rows.get(tid)
            if row is not None:
                self._step_rows[tid] = row
            self._add_widget(card, "plan")
        if row is not None:
            row.set_done(
                duration_ms=duration_ms, failed=not success,
                result_text=result_text, error=error,
            )
            if not success and error:
                row.setToolTip(error)
        self._append_message(
            {"role": "agent", "content": "", "type": "step", "data": data}
        )

    def on_task_complete(self, data: dict) -> None:
        """Render the task completion summary."""
        self._append_message(
            {"role": "agent", "content": "", "type": "complete", "data": data}
        )
        self._add_widget(CompleteCard(data), "complete")

    def on_state_change(self, data: dict) -> None:
        """Update the bottom status bar from a state_change event."""
        state = data.get("new_state", "") or data.get("state", "")
        if state:
            self._set_state(state)

    def on_error(self, data: dict | str) -> None:
        """Render an error message as an agent card."""
        if isinstance(data, str):
            message = data
        else:
            message = (
                data.get("message")
                or data.get("error")
                or str(data)
            )
        self._append_message(
            {
                "role": "agent",
                "content": message,
                "type": "text",
                "data": {"error": True},
            }
        )
        self._add_widget(
            _AgentTextCard(f"⚠  {message}", icon="⚠️", accent=COLORS["error"]),
            "error",
        )
        # If a state is implied, reflect it.
        self.state_dot.setStyleSheet(f"color: {COLORS['error']}; font-size: 14px;")
        self.state_label.setText("错误")
        self.state_label.setStyleSheet(
            f"color: {COLORS['error']}; font-weight: bold;"
        )

    # ── State helpers ──────────────────────────────────────────────────────
    def _set_state(self, state: str) -> None:
        self._current_state = state
        label, color = STATE_DISPLAY.get(state, (state, COLORS["text_secondary"]))
        self.state_dot.setStyleSheet(f"color: {color}; font-size: 14px;")
        self.state_label.setText(label)
        self.state_label.setStyleSheet(
            f"color: {color}; font-weight: bold;"
        )
        # Toggle pause/resume label based on state.
        if state == "paused":
            self.pause_btn.setText("继续")
            try:
                self.pause_btn.clicked.disconnect()
            except RuntimeError:
                pass
            self.pause_btn.clicked.connect(
                lambda: self.control_requested.emit("resume")
            )
        else:
            self.pause_btn.setText("暂停")
            try:
                self.pause_btn.clicked.disconnect()
            except RuntimeError:
                pass
            self.pause_btn.clicked.connect(
                lambda: self.control_requested.emit("pause")
            )

    def set_state(self, state: str) -> None:
        """Public state setter (host may call this directly)."""
        self._set_state(state)


# ── Small local helpers (kept private to this module) ──────────────────────

def _make_button(text: str, primary: bool = False, flat: bool = False) -> "QPushButton":
    """Create a styled QPushButton without importing QPushButton at top scope
    twice (imported lazily here to keep the top-level import list focused)."""
    from PySide6.QtWidgets import QPushButton

    btn = QPushButton(text)
    if primary:
        btn.setObjectName("primary")
    if flat:
        btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent;"
            f" color: {COLORS['text_secondary']}; border: none; padding: 6px 12px; }}"
            f"QPushButton:hover {{ color: {COLORS['text_primary']}; }}"
        )
    return btn
