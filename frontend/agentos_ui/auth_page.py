"""登录 / 注册页面。

提供统一的身份认证界面：
- 内部使用 QStackedWidget 在「登录」与「注册」两个视图间切换。
- 使用 urllib.request 进行 HTTP 调用（与现有代码风格保持一致）。
- 所有网络请求放在独立线程中执行，避免阻塞 UI。
- 登录成功后通过 ``login_success`` 信号携带用户数据向外发射。
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)

# 后端 API 基地址
_API_BASE = "http://127.0.0.1:8765"


class AuthPage(QWidget):
    """登录 / 注册页面组件。

    Signals:
        login_success(dict): 登录成功时发射，携带后端返回的用户数据。
        login_result_ready(dict):  登录线程回传结果（内部使用）。
        register_result_ready(dict): 注册线程回传结果（内部使用）。
    """

    # 对外信号：登录成功，携带用户数据
    login_success = Signal(dict)
    # 内部信号：登录 / 注册工作线程把结果交回主线程
    login_result_ready = Signal(dict)
    register_result_ready = Signal(dict)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("AuthPage")
        # 连接内部信号 -> 主线程回调
        self.login_result_ready.connect(self._on_login_result)
        self.register_result_ready.connect(self._on_register_result)
        self._setup_ui()
        self._apply_style()

    # ── UI 构建 ────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        """搭建整体界面：居中的卡片 + 堆叠的登录/注册视图。"""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)

        # 居中卡片容器
        self._card = QFrame()
        self._card.setObjectName("authCard")
        self._card.setFixedWidth(360)
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(28, 32, 28, 28)
        card_layout.setSpacing(14)

        # 顶部品牌区
        brand_layout = QHBoxLayout()
        brand_layout.setSpacing(10)
        logo = QLabel("🤖")
        logo.setStyleSheet("font-size: 28px;")
        brand_layout.addWidget(logo)
        title = QLabel("Agent OS")
        title.setObjectName("brandTitle")
        brand_layout.addWidget(title)
        brand_layout.addStretch()
        card_layout.addLayout(brand_layout)

        subtitle = QLabel("统一智能体操作平台")
        subtitle.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
        card_layout.addWidget(subtitle)

        card_layout.addSpacing(6)

        # 堆叠窗口：0=登录，1=注册
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_login_view())
        self.stack.addWidget(self._build_register_view())
        card_layout.addWidget(self.stack)

        outer.addWidget(self._card, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(1)

    def _build_login_view(self) -> QWidget:
        """构建登录视图。"""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        heading = QLabel("登录")
        heading.setObjectName("formTitle")
        layout.addWidget(heading)

        self.login_username = self._make_input("用户名")
        layout.addWidget(self.login_username)

        self.login_password = self._make_input("密码", password=True)
        layout.addWidget(self.login_password)

        # 内联错误提示
        self.login_error = self._make_error_label()
        layout.addWidget(self.login_error)

        self.login_btn = QPushButton("登 录")
        self.login_btn.setObjectName("primary")
        self.login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.login_btn.clicked.connect(self._on_login_clicked)
        layout.addWidget(self.login_btn)

        # 切换到注册
        self.to_register_link = QLabel('<a href="register">没有账号？注册</a>')
        self.to_register_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.to_register_link.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.to_register_link.linkActivated.connect(
            lambda: self._switch_to(1)
        )
        layout.addWidget(self.to_register_link)

        layout.addStretch()
        return view

    def _build_register_view(self) -> QWidget:
        """构建注册视图。"""
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        heading = QLabel("注册新账号")
        heading.setObjectName("formTitle")
        layout.addWidget(heading)

        self.reg_username = self._make_input("用户名")
        layout.addWidget(self.reg_username)

        self.reg_password = self._make_input("密码", password=True)
        layout.addWidget(self.reg_password)

        self.reg_confirm = self._make_input("确认密码", password=True)
        layout.addWidget(self.reg_confirm)

        self.reg_display = self._make_input("显示名称（可选）")
        layout.addWidget(self.reg_display)

        self.reg_error = self._make_error_label()
        layout.addWidget(self.reg_error)

        self.register_btn = QPushButton("注 册")
        self.register_btn.setObjectName("primary")
        self.register_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.register_btn.clicked.connect(self._on_register_clicked)
        layout.addWidget(self.register_btn)

        self.to_login_link = QLabel('<a href="login">已有账号？登录</a>')
        self.to_login_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.to_login_link.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.to_login_link.linkActivated.connect(
            lambda: self._switch_to(0)
        )
        layout.addWidget(self.to_login_link)

        layout.addStretch()
        return view

    # ── 小工具方法 ────────────────────────────────────────────

    @staticmethod
    def _make_input(placeholder: str, password: bool = False) -> QLineEdit:
        """创建统一样式的输入框。"""
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setMinimumHeight(38)
        if password:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        return edit

    @staticmethod
    def _make_error_label() -> QLabel:
        """创建内联错误标签（默认隐藏）。"""
        label = QLabel("")
        label.setWordWrap(True)
        label.setStyleSheet(f"color: {COLORS['error']}; font-size: 12px;")
        label.setVisible(False)
        return label

    def _apply_style(self) -> None:
        """应用深色主题样式。"""
        self.setStyleSheet(f"""
            QWidget#AuthPage {{
                background-color: {COLORS['bg_primary']};
            }}
            QFrame#authCard {{
                background-color: {COLORS['bg_secondary']};
                border: 1px solid {COLORS['border']};
                border-radius: {COLORS['radius']};
            }}
            QLabel#brandTitle {{
                font-size: 22px;
                font-weight: bold;
                color: {COLORS['text_primary']};
            }}
            QLabel#formTitle {{
                font-size: 15px;
                font-weight: bold;
                color: {COLORS['accent']};
            }}
            QLineEdit {{
                background-color: {COLORS['bg_input']};
                color: {COLORS['text_primary']};
                border: 1px solid {COLORS['border']};
                border-radius: 6px;
                padding: 8px 10px;
                selection-background-color: {COLORS['accent']};
            }}
            QLineEdit:focus {{
                border-color: {COLORS['accent']};
            }}
            QPushButton#primary {{
                background-color: {COLORS['accent']};
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 9px 16px;
                font-weight: bold;
            }}
            QPushButton#primary:hover {{
                background-color: #9098ff;
            }}
            QPushButton#primary:pressed {{
                background-color: #6878f0;
            }}
            QPushButton#primary:disabled {{
                background-color: {COLORS['bg_input']};
                color: {COLORS['text_secondary']};
            }}
            QLabel a {{
                color: {COLORS['accent']};
                text-decoration: none;
            }}
            QLabel a:hover {{
                text-decoration: underline;
            }}
        """)

    def _switch_to(self, index: int) -> None:
        """切换堆叠视图并清空错误提示。"""
        self.stack.setCurrentIndex(index)
        # 重置两个错误标签：隐藏并恢复为错误色
        for label in (self.login_error, self.reg_error):
            label.setText("")
            label.setStyleSheet(
                f"color: {COLORS['error']}; font-size: 12px;"
            )
            label.setVisible(False)

    def _show_error(self, label: QLabel, message: str) -> None:
        """在指定标签上显示错误信息（统一恢复错误色）。"""
        label.setText(message)
        label.setStyleSheet(f"color: {COLORS['error']}; font-size: 12px;")
        label.setVisible(bool(message))

    # ── 登录逻辑 ──────────────────────────────────────────────

    def _on_login_clicked(self) -> None:
        """点击登录按钮：校验输入后异步请求后端。"""
        username = self.login_username.text().strip()
        password = self.login_password.text()
        if not username or not password:
            self._show_error(self.login_error, "请输入用户名和密码")
            return
        self._show_error(self.login_error, "")
        self.login_btn.setEnabled(False)
        self.login_btn.setText("登录中...")
        threading.Thread(
            target=self._login_thread,
            args=(username, password),
            daemon=True,
        ).start()

    def _login_thread(self, username: str, password: str) -> None:
        """工作线程：调用登录接口。"""
        try:
            payload = json.dumps(
                {"username": username, "password": password}
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{_API_BASE}/api/users/login",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
            # 通过信号把结果交回主线程
            self.login_result_ready.emit(data)
        except urllib.error.HTTPError as exc:
            msg = self._extract_error(exc)
            self.login_result_ready.emit({"_error": msg})
        except Exception as exc:  # noqa: BLE001
            logger.warning("登录请求失败: %s", exc)
            self.login_result_ready.emit({"_error": f"网络错误: {exc}"})

    # ── 注册逻辑 ──────────────────────────────────────────────

    def _on_register_clicked(self) -> None:
        """点击注册按钮：前端校验后异步请求后端。"""
        username = self.reg_username.text().strip()
        password = self.reg_password.text()
        confirm = self.reg_confirm.text()
        display = self.reg_display.text().strip()

        if not username or not password:
            self._show_error(self.reg_error, "用户名和密码不能为空")
            return
        if password != confirm:
            self._show_error(self.reg_error, "两次输入的密码不一致")
            return
        if len(password) < 6:
            self._show_error(self.reg_error, "密码至少需要 6 位")
            return

        self._show_error(self.reg_error, "")
        self.register_btn.setEnabled(False)
        self.register_btn.setText("注册中...")
        threading.Thread(
            target=self._register_thread,
            args=(username, password, display),
            daemon=True,
        ).start()

    def _register_thread(
        self, username: str, password: str, display_name: str
    ) -> None:
        """工作线程：调用注册接口，成功后提示并切换到登录视图。"""
        try:
            payload = json.dumps({
                "username": username,
                "password": password,
                "display_name": display_name,
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{_API_BASE}/api/users/register",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
            self.register_result_ready.emit(data)
        except urllib.error.HTTPError as exc:
            msg = self._extract_error(exc)
            self.register_result_ready.emit({"_error": msg})
        except Exception as exc:  # noqa: BLE001
            logger.warning("注册请求失败: %s", exc)
            self.register_result_ready.emit({"_error": f"网络错误: {exc}"})

    @staticmethod
    def _extract_error(exc: urllib.error.HTTPError) -> str:
        """从 HTTPError 响应体中解析错误描述。"""
        try:
            body = json.loads(exc.read())
            return body.get("detail") or body.get("error") or f"HTTP {exc.code}"
        except Exception:  # noqa: BLE001
            return f"HTTP {exc.code}"

    # ── 结果回调（主线程） ───────────────────────────────────

    def _on_login_result(self, data: dict) -> None:
        """处理登录结果（在主线程执行）。"""
        self.login_btn.setEnabled(True)
        self.login_btn.setText("登 录")
        if data.get("_error"):
            self._show_error(self.login_error, data["_error"])
            return
        if data.get("status") == "ok":
            self.login_success.emit(data)
        else:
            self._show_error(
                self.login_error, data.get("error", "登录失败，请重试")
            )

    def _on_register_result(self, data: dict) -> None:
        """处理注册结果（在主线程执行）。"""
        self.register_btn.setEnabled(True)
        self.register_btn.setText("注 册")
        if data.get("_error"):
            self._show_error(self.reg_error, data["_error"])
            return
        if data.get("status") == "created":
            # 注册成功：回填用户名、清空注册表单、切换到登录视图
            created_user = data.get("username", "")
            self.login_username.setText(self.reg_username.text())
            self.login_password.setText("")
            self.reg_password.setText("")
            self.reg_confirm.setText("")
            self.reg_display.setText("")
            # 切换前先在登录页给出成功提示
            self._switch_to(0)
            self._show_error(
                self.login_error,
                f"注册成功！用户名：{created_user}，请登录",
            )
            # 复用错误标签显示成功信息，改用成功色
            self.login_error.setStyleSheet(
                f"color: {COLORS['success']}; font-size: 12px;"
            )
            self.login_error.setVisible(True)
        else:
            self._show_error(
                self.reg_error, data.get("error", "注册失败，请重试")
            )
