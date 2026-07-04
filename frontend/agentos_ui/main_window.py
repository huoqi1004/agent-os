"""Unified Main Window for Agent OS — the central hub.

Replaces the scattered independent windows with a single QMainWindow
containing a sidebar navigation and QStackedWidget for page routing.

Pages:
  0. Login/Register (AuthPage)
  1. Dashboard (DashboardPage)
  2. Agent Chat (ChatPage)
  3. Sub-Agents (AgentsPage)
  4. Knowledge Base (KnowledgePage)
  5. Skill Management (SkillPage)
  6. Vibe Coding (CodePage)
  7. Settings (SettingsPage)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal, QObject, Slot
from PySide6.QtGui import QFont, QIcon, QPixmap, QAction
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from agentos_ui.theme import COLORS

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


class SidebarButton(QPushButton):
    """A sidebar navigation button with icon + label."""

    def __init__(self, icon: str, label: str, page_index: int) -> None:
        super().__init__()
        self.page_index = page_index
        self.setCheckable(True)
        self.setFixedHeight(48)
        self.setMinimumWidth(180)
        self.setText(f"  {icon}  {label}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                border-radius: {COLORS["radius"]};
                color: {COLORS["text_secondary"]};
                font-size: 14px;
                font-weight: 400;
                text-align: left;
                padding-left: 16px;
            }}
            QPushButton:hover {{
                background: {COLORS["bg_input"]};
                color: {COLORS["text_primary"]};
            }}
            QPushButton:checked {{
                background: {COLORS["bg_input"]};
                color: {COLORS["accent"]};
                font-weight: 600;
                border-left: 3px solid {COLORS["accent"]};
            }}
        """)


class UnifiedMainWindow(QMainWindow):
    """The unified Agent OS main window with sidebar navigation."""

    # Signal emitted when user logs out
    logout_requested = Signal()
    # Signal: local token fetched (used to cross thread boundary safely)
    _token_ready = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Agent OS — 智能助手")
        self.setMinimumSize(1100, 700)
        self.resize(1280, 800)
        self._user_data = None
        self._ws_client = None
        self._auth_token = ""

        # Central widget
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── Sidebar ──
        self.sidebar = self._build_sidebar()
        main_layout.addWidget(self.sidebar)

        # ── Page Stack ──
        self.stack = QStackedWidget()
        self.stack.setStyleSheet(f"background: {COLORS['bg_primary']};")
        main_layout.addWidget(self.stack, stretch=1)

        # ── Pages ──
        # Lazy imports to avoid circular deps
        from agentos_ui.auth_page import AuthPage
        from agentos_ui.dashboard_page import DashboardPage
        from agentos_ui.chat_page import ChatPage
        from agentos_ui.agents_page import AgentsPage
        from agentos_ui.knowledge_page import KnowledgePage
        from agentos_ui.skill_page import SkillPage
        from agentos_ui.code_page import CodePage
        from agentos_ui.settings_page import SettingsPage

        self.auth_page = AuthPage()
        self.dashboard_page = DashboardPage()
        self.chat_page = ChatPage()
        self.agents_page = AgentsPage()
        self.knowledge_page = KnowledgePage()
        self.skill_page = SkillPage()
        self.code_page = CodePage()
        self.settings_page = SettingsPage()

        # Page indices: 0=auth, 1=dashboard, 2=chat, 3=agents, 4=knowledge, 5=skills, 6=code, 7=settings
        self.stack.addWidget(self.auth_page)        # 0
        self.stack.addWidget(self.dashboard_page)    # 1
        self.stack.addWidget(self.chat_page)         # 2
        self.stack.addWidget(self.agents_page)       # 3
        self.stack.addWidget(self.knowledge_page)    # 4
        self.stack.addWidget(self.skill_page)        # 5
        self.stack.addWidget(self.code_page)         # 6
        self.stack.addWidget(self.settings_page)     # 7

        # ── Connect signals ──
        self._connect_signals()

        # Token-ready signal: safely distribute token on the main thread
        self._token_ready.connect(self._on_token_ready)

        # Show auth page first
        self.stack.setCurrentIndex(0)
        self._set_sidebar_visible(False)

        # Apply window styling
        self.setStyleSheet(f"""
            QMainWindow {{
                background: {COLORS['bg_primary']};
            }}
        """)

    def _build_sidebar(self) -> QFrame:
        """Build the sidebar navigation panel."""
        sidebar = QFrame()
        sidebar.setFixedWidth(200)
        sidebar.setStyleSheet(f"""
            QFrame {{
                background: {COLORS['bg_secondary']};
                border-right: 1px solid {COLORS['border']};
            }}
        """)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(8, 16, 8, 16)
        layout.setSpacing(4)

        # Logo / Title
        logo = QLabel("🤖 Agent OS")
        logo.setFixedHeight(56)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet(f"""
            QLabel {{
                color: {COLORS['accent']};
                font-size: 18px;
                font-weight: 700;
                border-bottom: 1px solid {COLORS['border']};
                margin-bottom: 8px;
            }}
        """)
        layout.addWidget(logo)

        # Nav buttons
        self.nav_buttons: list[SidebarButton] = []
        nav_items = [
            ("📊", "首页仪表盘", 1),
            ("💬", "智能体对话", 2),
            ("🤖", "子Agent", 3),
            ("📚", "知识库", 4),
            ("📦", "Skill管理", 5),
            ("💻", "Vibe Coding", 6),
            ("⚙", "设置", 7),
        ]
        for icon, label, idx in nav_items:
            btn = SidebarButton(icon, label, idx)
            btn.clicked.connect(lambda checked=False, i=idx: self._navigate_to(i))
            self.nav_buttons.append(btn)
            layout.addWidget(btn)

        layout.addStretch()

        # User info at bottom
        self.user_label = QLabel("未登录")
        self.user_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.user_label.setStyleSheet(f"""
            QLabel {{
                color: {COLORS['text_secondary']};
                font-size: 12px;
                padding: 8px;
                border-top: 1px solid {COLORS['border']};
            }}
        """)
        layout.addWidget(self.user_label)

        # Logout button
        self.logout_btn = QPushButton("退出登录")
        self.logout_btn.setFixedHeight(36)
        self.logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logout_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: 1px solid {COLORS['border']};
                border-radius: {COLORS['radius']};
                color: {COLORS['text_secondary']};
                font-size: 13px;
            }}
            QPushButton:hover {{
                border-color: {COLORS['error']};
                color: {COLORS['error']};
            }}
        """)
        self.logout_btn.clicked.connect(self._on_logout)
        self.logout_btn.setVisible(False)
        layout.addWidget(self.logout_btn)

        return sidebar

    def _connect_signals(self) -> None:
        """Connect page signals to navigation and WS client."""
        # Auth → main
        self.auth_page.login_success.connect(self._on_login_success)

        # Dashboard navigation
        self.dashboard_page.navigate_to.connect(self._on_navigate_from_dashboard)

        # Settings logout
        self.settings_page.logout_requested.connect(self._on_logout)

    def set_ws_client(self, ws_client) -> None:
        """Connect the WebSocket client to pages."""
        self._ws_client = ws_client

        # Chat page ← WS signals
        ws_client.task_plan.connect(self.chat_page.on_task_plan)
        ws_client.step_update.connect(self.chat_page.on_step_update)
        ws_client.step_complete.connect(self.chat_page.on_step_complete)
        ws_client.task_complete.connect(self.chat_page.on_task_complete)
        ws_client.state_change.connect(self.chat_page.on_state_change)
        ws_client.error.connect(self.chat_page.on_error)

        # Chat page → WS send
        self.chat_page.command_submitted.connect(ws_client.send_command)
        self.chat_page.control_requested.connect(
            lambda action: ws_client.send_control(action)
        )

    def _on_login_success(self, user_data: dict) -> None:
        """Handle successful login."""
        self._user_data = user_data
        username = user_data.get("display_name") or user_data.get("username", "用户")
        self.user_label.setText(f"👤 {username}")

        # Get local token for API calls
        self._fetch_local_token()

        # Navigate to dashboard
        self._navigate_to(1)
        self._set_sidebar_visible(True)
        self.logout_btn.setVisible(True)

        # Pass user data to pages
        self.dashboard_page.set_user_data(user_data)
        self.settings_page.set_user_data(user_data)

        # Refresh dashboard
        self.dashboard_page.refresh()

    def _fetch_local_token(self) -> None:
        """Fetch the local API token for REST calls (thread-safe).

        The HTTP request runs in a daemon thread; once done, it emits
        ``_token_ready`` which is handled on the main thread so that
        GUI components are never touched from a worker thread.
        """
        import urllib.request
        import json

        def _fetch():
            try:
                req = urllib.request.Request("http://127.0.0.1:8765/api/auth/token")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read())
                    token = data.get("token", "")
                    if token:
                        self._token_ready.emit(token)
            except Exception as e:
                logger.warning("Failed to fetch local token: %s", e)

        import threading
        t = threading.Thread(target=_fetch, daemon=True)
        t.start()

    @Slot(str)
    def _on_token_ready(self, token: str) -> None:
        """Distribute the local API token to all pages (main thread)."""
        self._auth_token = token
        self.dashboard_page.refresh()
        self.agents_page.set_token(token)
        self.knowledge_page.set_token(token)
        self.skill_page.set_token(token)
        self.code_page.set_token(token)
        self.settings_page.set_token(token)

    def _navigate_to(self, index: int) -> None:
        """Navigate to a page by index."""
        self.stack.setCurrentIndex(index)

        # Update sidebar button states
        for btn in self.nav_buttons:
            btn.setChecked(btn.page_index == index)

        # Refresh page on navigation
        if index == 1:
            self.dashboard_page.refresh()
        elif index == 4:
            self.knowledge_page.refresh()

    def _on_navigate_from_dashboard(self, target: str) -> None:
        """Handle navigation signal from dashboard quick actions."""
        mapping = {
            "task": 2,      # Chat page
            "market": 3,    # Agents page (finance tab)
            "content": 3,   # Agents page (content tab)
            "outsourcing": 3,  # Agents page (freelance tab)
        }
        idx = mapping.get(target, 1)
        self._navigate_to(idx)

        # Switch to specific tab in agents page
        if target == "market":
            self.agents_page.switch_to("market")
        elif target == "content":
            self.agents_page.switch_to("content")
        elif target == "outsourcing":
            self.agents_page.switch_to("outsourcing")

    def _on_logout(self) -> None:
        """Handle logout."""
        self._user_data = None
        self._auth_token = ""
        self.user_label.setText("未登录")
        self.logout_btn.setVisible(False)
        self._set_sidebar_visible(False)
        self.stack.setCurrentIndex(0)

        # Clear pages
        self.chat_page.clear_conversation()

        # Reconnect WS if needed
        if self._ws_client:
            self._ws_client.stop()
            self._ws_client.start()

    def _set_sidebar_visible(self, visible: bool) -> None:
        """Show/hide the sidebar."""
        self.sidebar.setVisible(visible)

    def keyPressEvent(self, event) -> None:
        """Handle keyboard shortcuts."""
        # Ctrl+1-6 for page navigation
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            key = event.key()
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_7:
                idx = key - Qt.Key.Key_1 + 1  # Pages 1-6
                if self._user_data:  # Only if logged in
                    self._navigate_to(idx)
                    return
        super().keyPressEvent(event)
