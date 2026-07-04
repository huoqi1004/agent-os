"""嵌入式设置页面（SettingsPage）。

非独立窗口的 QWidget，通过 QTabWidget 承载四个标签页：

1. **LLM 配置** — API Key / Base URL / 模型下拉 / Temperature 滑块 /
   Max Tokens 微调框，「测试连接」与「保存」（PUT /api/config）。
2. **语音设置** — STT 模型 / TTS 语音 / TTS 语速 / TTS 音量 /
   静默模式 / 长按触发阈值，「试听」（edge-tts 子进程）与「保存」。
3. **自动化设置** — 二次确认 / 截图保存 / 截图路径 / 操作间隔 /
   超时 / 鼠标轨迹 / 高亮目标，「保存」。
4. **账户** — 展示当前用户信息；清除对话历史（DELETE /api/conversation）、
   清除所有记忆（DELETE /api/memory）、导出日志（GET /api/history），
   退出登录发射 ``logout_requested`` 信号。

所有 HTTP 调用均使用 ``urllib.request`` 并在 ``threading.Thread`` 中执行，
结果通过 ``_api_done`` 信号交回主线程渲染，避免阻塞 UI。
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)

# 后端 API 基地址
_API_BASE = "http://127.0.0.1:8765"

# 模型预设
_LLM_MODELS = ["deepseek-chat", "deepseek-reasoner"]
_STT_MODELS = ["tiny", "base", "small", "medium"]
_TTS_VOICES = [
    "zh-CN-XiaoxiaoNeural",
    "zh-CN-YunxiNeural",
    "zh-CN-YunjianNeural",
    "zh-CN-XiaoyiNeural",
]


class SettingsPage(QWidget):
    """嵌入式设置页面。

    Signals:
        config_saved(dict): 任一标签页保存成功后发射，携带当前完整配置。
        logout_requested(): 账户标签页点击「退出登录」时发射。
        _api_done(str, object): 内部信号，工作线程回传 (action, result)。
    """

    config_saved = Signal(dict)
    logout_requested = Signal()
    _api_done = Signal(str, object)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("SettingsPage")
        self._token: str = ""
        self._user_data: dict = {}
        self._busy: bool = False  # 防止并发提交

        self._setup_ui()
        self._apply_style()
        # 工作线程结果 -> 主线程回调
        self._api_done.connect(self._on_api_done)

    # ── UI 构建 ────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_llm_tab(), "🤖 LLM 配置")
        self.tabs.addTab(self._build_voice_tab(), "🎙️ 语音设置")
        self.tabs.addTab(self._build_automation_tab(), "⚙️ 自动化设置")
        self.tabs.addTab(self._build_account_tab(), "👤 账户")
        root.addWidget(self.tabs)

    # ── Tab 1: LLM 配置 ───────────────────────────────────────

    def _build_llm_tab(self) -> QWidget:
        tab = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(14)

        group = QGroupBox("LLM 配置")
        form = QFormLayout(group)
        form.setSpacing(10)

        # API Key（密码模式 + 显示切换）
        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText("sk-...")
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        key_row.addWidget(self.api_key_input, 1)
        self.show_key_btn = QPushButton("👁")
        self.show_key_btn.setFixedSize(36, 30)
        self.show_key_btn.setCheckable(True)
        self.show_key_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_key_btn.toggled.connect(self._toggle_api_key_visibility)
        key_row.addWidget(self.show_key_btn)
        form.addRow("API Key:", key_row)

        # Base URL
        self.base_url_input = QLineEdit("https://api.deepseek.com")
        self.base_url_input.setPlaceholderText("https://api.deepseek.com")
        form.addRow("Base URL:", self.base_url_input)

        # 模型下拉
        self.model_input = QComboBox()
        self.model_input.setEditable(True)
        self.model_input.addItems(_LLM_MODELS)
        form.addRow("模型:", self.model_input)

        # Temperature 滑块（0.0 - 2.0）
        self.temp_slider = QSlider(Qt.Orientation.Horizontal)
        self.temp_slider.setRange(0, 200)
        self.temp_slider.setValue(70)
        self.temp_label = QLabel("0.7")
        self.temp_label.setFixedWidth(36)
        self.temp_slider.valueChanged.connect(
            lambda v: self.temp_label.setText(f"{v / 100:.1f}")
        )
        temp_row = QHBoxLayout()
        temp_row.setSpacing(8)
        temp_row.addWidget(self.temp_slider, 1)
        temp_row.addWidget(self.temp_label)
        form.addRow("Temperature:", temp_row)

        # Max Tokens
        self.max_tokens_input = QSpinBox()
        self.max_tokens_input.setRange(256, 32768)
        self.max_tokens_input.setValue(4096)
        self.max_tokens_input.setSingleStep(256)
        form.addRow("Max Tokens:", self.max_tokens_input)

        # 测试连接 + 结果
        self.test_btn = QPushButton("🔄 测试连接")
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.clicked.connect(self._on_test_connection)
        self.test_result = QLabel("")
        self.test_result.setWordWrap(True)
        form.addRow("", self.test_btn)
        form.addRow("", self.test_result)

        layout.addWidget(group)

        # 保存按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.save_llm_btn = QPushButton("💾 保存")
        self.save_llm_btn.setObjectName("primary")
        self.save_llm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_llm_btn.clicked.connect(self._on_save_llm)
        btn_row.addWidget(self.save_llm_btn)
        layout.addLayout(btn_row)

        layout.addStretch()
        scroll.setWidget(content)

        wrap = QVBoxLayout(tab)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(scroll)
        return tab

    def _toggle_api_key_visibility(self, checked: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        self.api_key_input.setEchoMode(mode)

    # ── Tab 2: 语音设置 ────────────────────────────────────────

    def _build_voice_tab(self) -> QWidget:
        tab = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(14)

        group = QGroupBox("语音配置")
        form = QFormLayout(group)
        form.setSpacing(10)

        # STT 模型
        self.stt_model_combo = QComboBox()
        self.stt_model_combo.addItems(_STT_MODELS)
        self.stt_model_combo.setCurrentText("base")
        form.addRow("STT 模型:", self.stt_model_combo)

        # TTS 语音
        self.tts_voice_combo = QComboBox()
        self.tts_voice_combo.addItems(_TTS_VOICES)
        form.addRow("TTS 语音:", self.tts_voice_combo)

        # TTS 语速
        self.tts_rate_slider = QSlider(Qt.Orientation.Horizontal)
        self.tts_rate_slider.setRange(50, 200)
        self.tts_rate_slider.setValue(100)
        self.tts_rate_label = QLabel("1.0x")
        self.tts_rate_label.setFixedWidth(40)
        self.tts_rate_slider.valueChanged.connect(
            lambda v: self.tts_rate_label.setText(f"{v / 100:.1f}x")
        )
        rate_row = QHBoxLayout()
        rate_row.setSpacing(8)
        rate_row.addWidget(self.tts_rate_slider, 1)
        rate_row.addWidget(self.tts_rate_label)
        form.addRow("TTS 语速:", rate_row)

        # TTS 音量
        self.tts_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.tts_volume_slider.setRange(0, 100)
        self.tts_volume_slider.setValue(100)
        self.tts_volume_label = QLabel("1.0")
        self.tts_volume_label.setFixedWidth(40)
        self.tts_volume_slider.valueChanged.connect(
            lambda v: self.tts_volume_label.setText(f"{v / 100:.1f}")
        )
        vol_row = QHBoxLayout()
        vol_row.setSpacing(8)
        vol_row.addWidget(self.tts_volume_slider, 1)
        vol_row.addWidget(self.tts_volume_label)
        form.addRow("TTS 音量:", vol_row)

        # 静默模式
        self.silent_check = QCheckBox("静默模式（不播放语音反馈）")
        form.addRow("", self.silent_check)

        # 长按触发阈值
        self.long_press_slider = QSlider(Qt.Orientation.Horizontal)
        self.long_press_slider.setRange(100, 1000)
        self.long_press_slider.setValue(300)
        self.long_press_label = QLabel("300ms")
        self.long_press_label.setFixedWidth(48)
        self.long_press_slider.valueChanged.connect(
            lambda v: self.long_press_label.setText(f"{v}ms")
        )
        lp_row = QHBoxLayout()
        lp_row.setSpacing(8)
        lp_row.addWidget(self.long_press_slider, 1)
        lp_row.addWidget(self.long_press_label)
        form.addRow("长按触发阈值:", lp_row)

        # 试听按钮
        self.preview_btn = QPushButton("🔊 试听")
        self.preview_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_btn.clicked.connect(self._on_preview_tts)
        form.addRow("", self.preview_btn)

        layout.addWidget(group)

        # 保存按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.save_voice_btn = QPushButton("💾 保存")
        self.save_voice_btn.setObjectName("primary")
        self.save_voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_voice_btn.clicked.connect(self._on_save_voice)
        btn_row.addWidget(self.save_voice_btn)
        layout.addLayout(btn_row)

        layout.addStretch()
        scroll.setWidget(content)

        wrap = QVBoxLayout(tab)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(scroll)
        return tab

    # ── Tab 3: 自动化设置 ──────────────────────────────────────

    def _build_automation_tab(self) -> QWidget:
        tab = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(14)

        group = QGroupBox("自动化配置")
        form = QFormLayout(group)
        form.setSpacing(10)

        self.confirm_check = QCheckBox("启用敏感操作二次确认")
        self.confirm_check.setChecked(True)
        form.addRow("", self.confirm_check)

        self.screenshot_check = QCheckBox("每步执行后截图保存")
        form.addRow("", self.screenshot_check)

        # 截图路径 + 浏览
        self.screenshot_path = QLineEdit()
        self.screenshot_path.setPlaceholderText("截图保存路径（留空使用默认）")
        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        path_row.addWidget(self.screenshot_path, 1)
        browse_btn = QPushButton("📁")
        browse_btn.setFixedSize(36, 30)
        browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        browse_btn.clicked.connect(self._browse_screenshot_dir)
        path_row.addWidget(browse_btn)
        form.addRow("截图路径:", path_row)

        # 操作间隔
        self.interval_input = QSpinBox()
        self.interval_input.setRange(0, 5000)
        self.interval_input.setValue(200)
        self.interval_input.setSingleStep(50)
        self.interval_input.setSuffix(" ms")
        form.addRow("操作间隔:", self.interval_input)

        # 超时
        self.timeout_input = QSpinBox()
        self.timeout_input.setRange(5, 300)
        self.timeout_input.setValue(30)
        self.timeout_input.setSuffix(" 秒")
        form.addRow("超时时间:", self.timeout_input)

        self.trace_check = QCheckBox("显示鼠标移动轨迹")
        form.addRow("", self.trace_check)

        self.highlight_check = QCheckBox("执行前高亮目标控件")
        form.addRow("", self.highlight_check)

        layout.addWidget(group)

        # 保存按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.save_auto_btn = QPushButton("💾 保存")
        self.save_auto_btn.setObjectName("primary")
        self.save_auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_auto_btn.clicked.connect(self._on_save_automation)
        btn_row.addWidget(self.save_auto_btn)
        layout.addLayout(btn_row)

        layout.addStretch()
        scroll.setWidget(content)

        wrap = QVBoxLayout(tab)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(scroll)
        return tab

    def _browse_screenshot_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择截图保存路径")
        if d:
            self.screenshot_path.setText(d)

    # ── Tab 4: 账户 ───────────────────────────────────────────

    def _build_account_tab(self) -> QWidget:
        tab = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(14)

        group = QGroupBox("账户信息")
        info_form = QFormLayout(group)
        info_form.setSpacing(10)

        self.username_label = QLabel("--")
        self.username_label.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-weight: bold;"
        )
        info_form.addRow("用户名:", self.username_label)

        self.display_name_label = QLabel("--")
        self.display_name_label.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-weight: bold;"
        )
        info_form.addRow("显示名称:", self.display_name_label)

        layout.addWidget(group)

        # 危险操作区
        danger_group = QGroupBox("数据管理")
        danger_layout = QVBoxLayout(danger_group)
        danger_layout.setSpacing(10)

        self.clear_conv_btn = QPushButton("🗑 清除对话历史")
        self.clear_conv_btn.setObjectName("danger")
        self.clear_conv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_conv_btn.clicked.connect(self._on_clear_conversation)
        danger_layout.addWidget(self.clear_conv_btn)

        self.clear_mem_btn = QPushButton("🧠 清除所有记忆")
        self.clear_mem_btn.setObjectName("danger")
        self.clear_mem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_mem_btn.clicked.connect(self._on_clear_memory)
        danger_layout.addWidget(self.clear_mem_btn)

        self.export_btn = QPushButton("📤 导出日志")
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.clicked.connect(self._on_export_logs)
        danger_layout.addWidget(self.export_btn)

        layout.addWidget(danger_group)

        # 退出登录
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.logout_btn = QPushButton("🚪 退出登录")
        self.logout_btn.setObjectName("danger")
        self.logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logout_btn.clicked.connect(self._on_logout)
        btn_row.addWidget(self.logout_btn)
        layout.addLayout(btn_row)

        layout.addStretch()
        scroll.setWidget(content)

        wrap = QVBoxLayout(tab)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(scroll)
        return tab

    # ── 主题样式 ──────────────────────────────────────────────

    def _apply_style(self) -> None:
        self.setStyleSheet(f"""
            QWidget#SettingsPage {{
                background-color: {COLORS['bg_primary']};
            }}
            QScrollArea {{
                border: none;
                background: transparent;
            }}
            QGroupBox {{
                background-color: {COLORS['bg_secondary']};
                border: 1px solid {COLORS['border']};
                border-radius: {COLORS['radius']};
                margin-top: 10px;
                padding-top: 10px;
                color: {COLORS['text_primary']};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
                color: {COLORS['accent']};
                font-weight: bold;
            }}
        """)

    # ── 对外接口 ──────────────────────────────────────────────

    def set_token(self, token: str) -> None:
        """设置后端认证 token。"""
        self._token = token or ""

    def set_user_data(self, user_data: dict) -> None:
        """设置当前登录用户信息并刷新账户标签页显示。"""
        self._user_data = user_data or {}
        self.username_label.setText(
            str(self._user_data.get("username") or "--")
        )
        self.display_name_label.setText(
            str(
                self._user_data.get("display_name")
                or self._user_data.get("name")
                or "--"
            )
        )

    # ── 配置收集 ──────────────────────────────────────────────

    def _collect_llm_config(self) -> dict:
        api_key = self.api_key_input.text().strip()
        # If the field shows only mask characters (unchanged from saved value),
        # pass empty string so backend uses its stored key
        if api_key and all(c in "•*" for c in api_key):
            api_key = ""
        return {
            "api_key": api_key,
            "base_url": self.base_url_input.text().strip(),
            "model": self.model_input.currentText().strip(),
            "temperature": self.temp_slider.value() / 100,
            "max_tokens": self.max_tokens_input.value(),
        }

    def _collect_voice_config(self) -> dict:
        return {
            "stt_model": self.stt_model_combo.currentText(),
            "tts_voice": self.tts_voice_combo.currentText(),
            "tts_rate": self.tts_rate_slider.value() / 100,
            "tts_volume": self.tts_volume_slider.value() / 100,
            "silent_mode": self.silent_check.isChecked(),
            "long_press_threshold_ms": self.long_press_slider.value(),
        }

    def _collect_automation_config(self) -> dict:
        return {
            "enable_confirmations": self.confirm_check.isChecked(),
            "save_screenshots": self.screenshot_check.isChecked(),
            "screenshot_dir": self.screenshot_path.text().strip(),
            "action_interval_ms": self.interval_input.value(),
            "timeout_seconds": self.timeout_input.value(),
            "show_mouse_trace": self.trace_check.isChecked(),
            "highlight_target": self.highlight_check.isChecked(),
        }

    def _full_config(self) -> dict:
        return {
            "llm": self._collect_llm_config(),
            "voice": self._collect_voice_config(),
            "automation": self._collect_automation_config(),
        }

    # ── HTTP 工具（在工作线程执行） ───────────────────────────

    def _resolve_token(self) -> str:
        """返回缓存 token，否则从 /api/auth/token 拉取（在工作线程调用）。"""
        if self._token:
            return self._token
        req = urllib.request.Request(f"{_API_BASE}/api/auth/token")
        with urllib.request.urlopen(req, timeout=8) as resp:
            tok = json.loads(resp.read()).get("token", "")
        if tok:
            self._token = tok
        return tok

    def _url(self, path: str, token: str) -> str:
        sep = "&" if "?" in path else "?"
        return f"{_API_BASE}{path}{sep}token={token}"

    def _run(self, action: str, target: Any, *args: Any) -> None:
        """在后台线程执行 target(*args)，结果通过 _api_done 信号回传。

        成功时回传 (action, result)；失败时回传 (action, {"_error": str})。
        """
        def _worker() -> None:
            try:
                result = target(*args)
                self._api_done.emit(action, result)
            except urllib.error.HTTPError as exc:
                msg = self._read_http_error(exc)
                self._api_done.emit(action, {"_error": f"HTTP {exc.code}: {msg}"})
            except urllib.error.URLError as exc:
                self._api_done.emit(action, {"_error": f"无法连接服务器: {exc.reason}"})
            except Exception as exc:  # noqa: BLE001
                logger.warning("API action %s 失败: %s", action, exc)
                self._api_done.emit(action, {"_error": str(exc)})

        threading.Thread(target=_worker, daemon=True).start()

    @staticmethod
    def _read_http_error(exc: urllib.error.HTTPError) -> str:
        try:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
                if isinstance(data, dict):
                    return str(data.get("detail") or data.get("error") or body)
            except ValueError:
                pass
            return body
        except Exception:  # noqa: BLE001
            return str(exc)

    # ── LLM 测试连接 ──────────────────────────────────────────

    def _on_test_connection(self) -> None:
        self.test_btn.setEnabled(False)
        self.test_result.setText("⏳ 测试中...")
        self.test_result.setStyleSheet(f"color: {COLORS['warning']};")
        self._run("llm_test", self._do_test_llm)

    def _do_test_llm(self) -> dict:
        token = self._resolve_token()
        # Collect current form values (pre-save test)
        config = self._collect_llm_config()
        body = json.dumps(config).encode("utf-8")
        url = self._url("/api/llm/test", token)
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())

    def _handle_llm_test(self, result: object) -> None:
        self.test_btn.setEnabled(True)
        if isinstance(result, dict) and result.get("_error"):
            self.test_result.setText(f"❌ 连接失败: {result['_error']}")
            self.test_result.setStyleSheet(f"color: {COLORS['error']};")
            return
        data = result if isinstance(result, dict) else {}
        msg = data.get("message", "连接成功")
        model = data.get("model", "")
        self.test_result.setText(f"✅ {msg}" + (f" ({model})" if model else ""))
        self.test_result.setStyleSheet(f"color: {COLORS['success']};")

    # ── 保存：LLM / 语音 / 自动化 ─────────────────────────────

    def _on_save_llm(self) -> None:
        if self._busy:
            return
        config = self._collect_llm_config()
        self._busy = True
        self.save_llm_btn.setEnabled(False)
        self.save_llm_btn.setText("保存中...")
        self._run("save_llm", self._do_save_config, "llm", config)

    def _on_save_voice(self) -> None:
        if self._busy:
            return
        config = self._collect_voice_config()
        self._busy = True
        self.save_voice_btn.setEnabled(False)
        self.save_voice_btn.setText("保存中...")
        self._run("save_voice", self._do_save_config, "voice", config)

    def _on_save_automation(self) -> None:
        if self._busy:
            return
        config = self._collect_automation_config()
        self._busy = True
        self.save_auto_btn.setEnabled(False)
        self.save_auto_btn.setText("保存中...")
        self._run("save_automation", self._do_save_config, "automation", config)

    def _do_save_config(self, section: str, config: dict) -> dict:
        # 直接以配置字典作为请求体提交至 PUT /api/config，
        # 与已有 config_window.py 的契约保持一致：后端按收到的键做合并更新。
        token = self._resolve_token()
        data = json.dumps(config).encode("utf-8")
        req = urllib.request.Request(
            self._url("/api/config", token),
            data=data,
            headers={"Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read())

    def _handle_save(self, result: object, label: str, button: QPushButton) -> None:
        self._busy = False
        button.setEnabled(True)
        button.setText("💾 保存")
        if isinstance(result, dict) and result.get("_error"):
            QMessageBox.warning(self, "保存失败", f"{label}配置保存失败：{result['_error']}")
            return
        QMessageBox.information(self, "保存成功", f"{label}配置已保存。")
        self.config_saved.emit(self._full_config())

    # ── 试听 TTS（edge-tts 子进程） ───────────────────────────

    def _on_preview_tts(self) -> None:
        if self._busy:
            return
        voice = self.tts_voice_combo.currentText()
        rate = self.tts_rate_slider.value() / 100
        volume = self.tts_volume_slider.value() / 100
        self._busy = True
        self.preview_btn.setEnabled(False)
        self.preview_btn.setText("试听中...")
        self._run("preview_tts", self._do_preview_tts, voice, rate, volume)

    def _do_preview_tts(self, voice: str, rate: float, volume: float) -> dict:
        text = "你好，这是语音测试。"
        tmp = tempfile.NamedTemporaryFile(
            suffix=".mp3", delete=False, dir=tempfile.gettempdir()
        )
        tmp_path = tmp.name
        tmp.close()
        try:
            cmd = [
                "edge-tts", "--voice", voice,
                "--rate", f"{int((rate - 1) * 100):+d}%",
                "--volume", f"{int((volume - 1) * 100):+d}%",
                "--text", text, "--write-media", tmp_path,
            ]
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=15,
            )
            if result.returncode != 0:
                return {"_error": result.stderr[:300] or "edge-tts 执行失败"}
            self._play_audio(tmp_path)
            return {"ok": True, "path": tmp_path}
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass

    @staticmethod
    def _play_audio(path: str) -> None:
        """跨平台播放音频文件。"""
        if sys.platform == "win32":
            import winsound  # type: ignore
            winsound.PlaySound(path, winsound.SND_FILENAME)
        elif sys.platform == "darwin":
            subprocess.run(["afplay", path], timeout=15)
        else:
            subprocess.run(["aplay", path], timeout=15)

    def _handle_preview_tts(self, result: object) -> None:
        self._busy = False
        self.preview_btn.setEnabled(True)
        self.preview_btn.setText("🔊 试听")
        if isinstance(result, dict) and result.get("_error"):
            QMessageBox.warning(
                self, "试听失败",
                f"播放失败：{result['_error']}\n请确认已安装 edge-tts（pip install edge-tts）。",
            )

    # ── 账户：清除对话历史 ────────────────────────────────────

    def _on_clear_conversation(self) -> None:
        reply = QMessageBox.question(
            self, "确认", "确定要清除所有对话历史吗？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.clear_conv_btn.setEnabled(False)
        self._run("clear_conversation", self._do_delete, "/api/conversation")

    # ── 账户：清除所有记忆 ────────────────────────────────────

    def _on_clear_memory(self) -> None:
        reply = QMessageBox.question(
            self, "确认", "确定要清除所有记忆数据吗？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.clear_mem_btn.setEnabled(False)
        self._run("clear_memory", self._do_delete, "/api/memory")

    def _do_delete(self, path: str) -> dict:
        token = self._resolve_token()
        req = urllib.request.Request(self._url(path, token), method="DELETE")
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read())

    # ── 账户：导出日志 ────────────────────────────────────────

    def _on_export_logs(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", "agentos_logs.json", "JSON Files (*.json)",
        )
        if not path:
            return
        self.export_btn.setEnabled(False)
        self.export_btn.setText("导出中...")
        self._run("export_logs", self._do_export_logs, path)

    def _do_export_logs(self, path: str) -> dict:
        token = self._resolve_token()
        req = urllib.request.Request(
            self._url("/api/history?limit=100", token)
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
        episodes = data.get("episodes", []) if isinstance(data, dict) else []
        export = {
            "export_time": _dt.datetime.now().isoformat(),
            "count": len(episodes),
            "history": data,
        }
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(export, fp, ensure_ascii=False, indent=2)
        return {"path": path, "count": len(episodes)}

    def _handle_export_logs(self, result: object) -> None:
        self.export_btn.setEnabled(True)
        self.export_btn.setText("📤 导出日志")
        if isinstance(result, dict) and result.get("_error"):
            QMessageBox.warning(self, "导出失败", f"导出日志失败：{result['_error']}")
            return
        count = result.get("count", 0) if isinstance(result, dict) else 0
        path = result.get("path", "") if isinstance(result, dict) else ""
        QMessageBox.information(
            self, "导出成功", f"已导出 {count} 条记录到：\n{path}",
        )

    # ── 账户：退出登录 ────────────────────────────────────────

    def _on_logout(self) -> None:
        reply = QMessageBox.question(
            self, "退出登录", "确定要退出当前账户吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.logout_requested.emit()

    # ── 结果回调（主线程） ───────────────────────────────────

    def _on_api_done(self, action: str, result: object) -> None:
        """分发工作线程回传的结果（在主线程执行）。"""
        if action == "llm_test":
            self._handle_llm_test(result)
        elif action == "save_llm":
            self._handle_save(result, "LLM", self.save_llm_btn)
        elif action == "save_voice":
            self._handle_save(result, "语音", self.save_voice_btn)
        elif action == "save_automation":
            self._handle_save(result, "自动化", self.save_auto_btn)
        elif action == "preview_tts":
            self._handle_preview_tts(result)
        elif action == "clear_conversation":
            self.clear_conv_btn.setEnabled(True)
            if isinstance(result, dict) and result.get("_error"):
                QMessageBox.warning(self, "清除失败", f"清除对话历史失败：{result['_error']}")
            else:
                QMessageBox.information(self, "已清除", "对话历史已清除。")
        elif action == "clear_memory":
            self.clear_mem_btn.setEnabled(True)
            if isinstance(result, dict) and result.get("_error"):
                QMessageBox.warning(self, "清除失败", f"清除记忆失败：{result['_error']}")
            else:
                QMessageBox.information(self, "已清除", "所有记忆数据已清除。")
        elif action == "export_logs":
            self._handle_export_logs(result)
