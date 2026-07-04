"""Skill Management Page — independent sidebar page.

Provides full CRUD for skills plus file upload (.md / .zip) support.
Replaces the SkillManagerTab that was previously embedded in AgentsPage.
"""

from __future__ import annotations

import json
import logging
import urllib.request
import urllib.error
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QTextEdit, QVBoxLayout, QWidget, QGroupBox, QSlider,
    QSizePolicy,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)
_API_BASE = "http://127.0.0.1:8765"


# ── HTTP Worker ─────────────────────────────────────────────────────────────

class _ApiWorker(QThread):
    result_ready = Signal(dict)
    error_occurred = Signal(str)
    token_acquired = Signal(str)

    def __init__(self, method: str, path: str, body: dict | None = None,
                 token: str = "") -> None:
        super().__init__()
        self._method = method.upper()
        self._path = path
        self._body = body
        self._token = token or ""

    def _build_url(self) -> str:
        sep = "&" if "?" in self._path else "?"
        return f"{_API_BASE}{self._path}{sep}token={self._token}"

    def _ensure_token(self) -> None:
        if self._token:
            return
        try:
            req = urllib.request.Request(f"{_API_BASE}/api/auth/token")
            with urllib.request.urlopen(req, timeout=5) as resp:
                tok = json.loads(resp.read()).get("token", "")
            if tok:
                self._token = tok
                self.token_acquired.emit(tok)
        except Exception:
            pass

    def run(self) -> None:
        self._ensure_token()
        url = self._build_url()
        try:
            if self._body is not None:
                data = json.dumps(self._body).encode("utf-8")
                req = urllib.request.Request(
                    url, data=data,
                    headers={"Content-Type": "application/json"},
                    method=self._method,
                )
            else:
                req = urllib.request.Request(url, method=self._method)
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                try:
                    result = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    result = {"text": raw.decode("utf-8", errors="replace")}
                if not isinstance(result, dict):
                    result = {"data": result}
                self.result_ready.emit(result)
        except urllib.error.HTTPError as exc:
            msg = self._read_http_error(exc)
            self.error_occurred.emit(f"HTTP {exc.code}: {msg}")
        except urllib.error.URLError as exc:
            self.error_occurred.emit(f"无法连接服务器: {exc.reason}")
        except Exception as exc:
            self.error_occurred.emit(str(exc))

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
        except Exception:
            return str(exc)


class _UploadWorker(QThread):
    """Upload a file to the backend as multipart/form-data."""
    result_ready = Signal(dict)
    error_occurred = Signal(str)
    token_acquired = Signal(str)

    def __init__(self, file_path: str, token: str = "") -> None:
        super().__init__()
        self._file_path = file_path
        self._token = token or ""

    def run(self) -> None:
        # Ensure token
        if not self._token:
            try:
                req = urllib.request.Request(f"{_API_BASE}/api/auth/token")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self._token = json.loads(resp.read()).get("token", "")
                if self._token:
                    self.token_acquired.emit(self._token)
            except Exception:
                pass

        if not self._token:
            self.error_occurred.emit("无法获取认证token")
            return

        try:
            file_path = Path(self._file_path)
            filename = file_path.name
            file_data = file_path.read_bytes()

            # Build multipart/form-data
            boundary = "----AgentOSBoundary7MA4YWxkTrZu0gW"
            body = (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8") + file_data + f"\r\n--{boundary}--\r\n".encode("utf-8")

            url = f"{_API_BASE}/api/skills/manage/upload?token={self._token}"
            req = urllib.request.Request(
                url, data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )

            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                self.result_ready.emit(result)

        except urllib.error.HTTPError as exc:
            msg = "上传失败"
            try:
                body = exc.read().decode("utf-8", errors="replace")
                data = json.loads(body)
                msg = str(data.get("detail") or data.get("error") or msg)
            except Exception:
                pass
            self.error_occurred.emit(f"HTTP {exc.code}: {msg}")
        except Exception as exc:
            self.error_occurred.emit(f"上传失败: {exc}")


# ── Skill Card ──────────────────────────────────────────────────────────────

class _SkillCard(QFrame):
    view_requested = Signal(str)
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    toggle_requested = Signal(str, bool)

    def __init__(self, skill_data: dict) -> None:
        super().__init__()
        self.skill_name = skill_data.get("name", "")
        self.skill_data = skill_data
        self._build()

    def _build(self) -> None:
        self.setStyleSheet(
            f"_SkillCard {{ background-color: {COLORS['bg_secondary']};"
            f" border: 1px solid {COLORS['border']}; border-radius: 8px; }}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)

        d = self.skill_data
        name = d.get("name", "Unknown")
        desc = d.get("description", "")
        version = d.get("version", "1.0.0")
        author = d.get("author", "")
        active = d.get("is_active", True)
        is_builtin = d.get("is_builtin", False)

        header = QHBoxLayout()
        icon = "📦" if is_builtin else "🔧"
        name_lbl = QLabel(f"{icon} {_esc(name)}")
        name_lbl.setStyleSheet(
            f"color: {COLORS['accent']}; font-weight: bold; font-size: 14px;"
        )
        header.addWidget(name_lbl)
        header.addStretch(1)

        ver_lbl = QLabel(f"v{version}")
        ver_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
        header.addWidget(ver_lbl)

        if active:
            status = QLabel("[启用]")
            status.setStyleSheet(f"color: {COLORS.get('success', '#4caf50')}; font-size: 12px;")
        else:
            status = QLabel("[禁用]")
            status.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
        header.addWidget(status)
        lay.addLayout(header)

        if desc:
            desc_lbl = QLabel(_esc(desc))
            desc_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
            desc_lbl.setWordWrap(True)
            lay.addWidget(desc_lbl)

        if author:
            author_lbl = QLabel(f"作者: {_esc(author)}")
            author_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
            lay.addWidget(author_lbl)

        # Tags
        tags_row = QHBoxLayout()
        if is_builtin:
            tag = QLabel("内置")
            tag.setStyleSheet(
                f"background: {COLORS.get('bg_input', '#333')}; color: {COLORS['text_secondary']};"
                f" font-size: 10px; padding: 2px 6px; border-radius: 3px;"
            )
            tags_row.addWidget(tag)
        if d.get("has_scripts"):
            tag2 = QLabel("含脚本")
            tag2.setStyleSheet(
                f"background: {COLORS.get('bg_input', '#333')}; color: {COLORS['text_secondary']};"
                f" font-size: 10px; padding: 2px 6px; border-radius: 3px;"
            )
            tags_row.addWidget(tag2)
        tags_row.addStretch(1)
        lay.addLayout(tags_row)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.btn_view = QPushButton("查看内容")
        self.btn_view.clicked.connect(lambda: self.view_requested.emit(self.skill_name))
        btn_row.addWidget(self.btn_view)

        if not is_builtin:
            self.btn_edit = QPushButton("编辑")
            self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(self.skill_name))
            btn_row.addWidget(self.btn_edit)

            self.btn_delete = QPushButton("删除")
            self.btn_delete.setStyleSheet(f"color: {COLORS.get('error', '#ef5350')};")
            self.btn_delete.clicked.connect(lambda: self.delete_requested.emit(self.skill_name))
            btn_row.addWidget(self.btn_delete)

        self.btn_toggle = QPushButton("禁用" if active else "启用")
        self.btn_toggle.clicked.connect(
            lambda: self.toggle_requested.emit(self.skill_name, not active)
        )
        btn_row.addWidget(self.btn_toggle)

        lay.addLayout(btn_row)


# ── Edit Dialog ─────────────────────────────────────────────────────────────

class _SkillEditDialog(QDialog):
    accepted_data = Signal(dict)

    def __init__(self, skill_data: dict | None = None, parent: QWidget | None = None) -> None:
        QDialog.__init__(self, parent)
        self._is_edit = skill_data is not None
        self.setWindowTitle("编辑Skill" if self._is_edit else "创建新Skill")
        self.setMinimumWidth(550)
        self._build_ui(skill_data or {})

    def _build_ui(self, data: dict) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self.name_input = QLineEdit(data.get("name", ""))
        self.name_input.setPlaceholderText("Skill名称，如：api-doc-generator")
        if self._is_edit:
            self.name_input.setReadOnly(True)
        layout.addWidget(QLabel("名称:"))
        layout.addWidget(self.name_input)

        self.desc_input = QLineEdit(data.get("description", ""))
        self.desc_input.setPlaceholderText("简短描述")
        layout.addWidget(QLabel("描述:"))
        layout.addWidget(self.desc_input)

        self.body_edit = QTextEdit(data.get("body", ""))
        self.body_edit.setPlaceholderText(
            "Markdown格式的Skill内容。\n\n"
            "## 触发条件\n描述何时使用这个Skill\n\n"
            "## 执行步骤\n1. ...\n2. ...\n\n"
            "## 注意事项\n..."
        )
        self.body_edit.setMinimumHeight(200)
        layout.addWidget(QLabel("Skill内容 (Markdown):"))
        layout.addWidget(self.body_edit)

        ver_row = QHBoxLayout()
        ver_row.addWidget(QLabel("版本:"))
        self.ver_input = QLineEdit(data.get("version", "1.0.0"))
        ver_row.addWidget(self.ver_input)
        ver_row.addStretch(1)
        layout.addLayout(ver_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        ok_btn = QPushButton("保存")
        ok_btn.setObjectName("primary")
        ok_btn.clicked.connect(self._on_accept)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def _on_accept(self) -> None:
        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "提示", "请输入Skill名称")
            return
        data = {
            "name": name,
            "description": self.desc_input.text().strip(),
            "body": self.body_edit.toPlainText().strip(),
            "version": self.ver_input.text().strip() or "1.0.0",
        }
        self.accepted_data.emit(data)
        self.accept()


# ── Main Skill Page ─────────────────────────────────────────────────────────

class SkillPage(QWidget):
    """Independent Skill management page with list, create, upload, and edit."""

    def __init__(self) -> None:
        super().__init__()
        self._token = ""
        self._skill_cards: dict[str, _SkillCard] = {}
        self._active_workers: list[QThread] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        # Header
        header = QHBoxLayout()
        title = QLabel("📦 Skill 技能管理")
        title.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-size: 22px; font-weight: 700;"
        )
        header.addWidget(title)
        header.addStretch(1)

        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.clicked.connect(self.load_skills)
        header.addWidget(self.btn_refresh)

        layout.addLayout(header)

        # Action bar
        action_row = QHBoxLayout()

        self.btn_create = QPushButton("✏️ 手动创建")
        self.btn_create.setObjectName("primary")
        self.btn_create.clicked.connect(self._show_create_dialog)
        action_row.addWidget(self.btn_create)

        self.btn_upload = QPushButton("📁 上传文件")
        self.btn_upload.clicked.connect(self._show_upload_dialog)
        action_row.addWidget(self.btn_upload)

        action_row.addStretch(1)

        self.count_label = QLabel("共 0 个Skill")
        self.count_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        action_row.addWidget(self.count_label)

        layout.addLayout(action_row)

        # Upload info bar (hidden by default)
        self.upload_info = QLabel("")
        self.upload_info.setStyleSheet(
            f"background: {COLORS.get('bg_input', '#333')};"
            f" color: {COLORS['text_secondary']};"
            f" padding: 8px 12px; border-radius: 6px; font-size: 12px;"
        )
        self.upload_info.setVisible(False)
        layout.addWidget(self.upload_info)

        # Scroll area for skill cards
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(
            f"QScrollArea {{ border: none; background: transparent; }}"
            f" QScrollBar:vertical {{"
            f" background: {COLORS['bg_secondary']}; width: 8px; border-radius: 4px;"
            f" }}"
            f" QScrollBar::handle:vertical {{"
            f" background: {COLORS['border']}; border-radius: 4px;"
            f" }}"
        )

        container = QWidget()
        self.cards_layout = QVBoxLayout(container)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        scroll.setWidget(container)
        layout.addWidget(scroll, stretch=1)

    # ── Token ────────────────────────────────────────────────

    def set_token(self, token: str) -> None:
        self._token = token
        if token:
            self.load_skills()

    # ── Load skills ──────────────────────────────────────────

    def load_skills(self) -> None:
        for card in self._skill_cards.values():
            card.deleteLater()
        self._skill_cards.clear()

        worker = _ApiWorker("GET", "/api/skills/manage/list", None, self._token)
        worker.result_ready.connect(self._on_skills_loaded)
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _on_skills_loaded(self, data: dict) -> None:
        skills = data.get("skills", [])
        self.count_label.setText(f"共 {len(skills)} 个Skill")

        for skill_data in skills:
            card = _SkillCard(skill_data)
            card.view_requested.connect(self._view_skill)
            card.edit_requested.connect(self._edit_skill)
            card.delete_requested.connect(self._delete_skill)
            card.toggle_requested.connect(self._toggle_skill)
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
            self._skill_cards[skill_data["name"]] = card

    # ── Create ───────────────────────────────────────────────

    def _show_create_dialog(self) -> None:
        dialog = _SkillEditDialog(parent=self)
        dialog.accepted_data.connect(self._on_create_submitted)
        dialog.exec()

    def _on_create_submitted(self, data: dict) -> None:
        worker = _ApiWorker("POST", "/api/skills/manage/create", data, self._token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    # ── View ─────────────────────────────────────────────────

    def _view_skill(self, name: str) -> None:
        worker = _ApiWorker("GET", f"/api/skills/manage/{name}/body", None, self._token)
        worker.result_ready.connect(lambda data: self._show_skill_body(name, data))
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _show_skill_body(self, name: str, data: dict) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Skill: {name}")
        dialog.setMinimumSize(600, 500)
        layout = QVBoxLayout(dialog)
        body_edit = QTextEdit()
        body_edit.setReadOnly(True)
        body_edit.setPlainText(data.get("body", ""))
        layout.addWidget(body_edit)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn)
        dialog.exec()

    # ── Edit ─────────────────────────────────────────────────

    def _edit_skill(self, name: str) -> None:
        worker = _ApiWorker("GET", f"/api/skills/manage/{name}/body", None, self._token)
        worker.result_ready.connect(lambda data: self._show_edit_dialog(name, data))
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _show_edit_dialog(self, name: str, body_data: dict) -> None:
        dialog = _SkillEditDialog(body_data, parent=self)
        dialog.accepted_data.connect(lambda data: self._on_edit_submitted(name, data))
        dialog.exec()

    def _on_edit_submitted(self, name: str, data: dict) -> None:
        worker = _ApiWorker("PUT", f"/api/skills/manage/{name}", data, self._token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    # ── Delete ───────────────────────────────────────────────

    def _delete_skill(self, name: str) -> None:
        reply = QMessageBox.question(
            self, "确认删除", f"确定要删除Skill '{name}'吗？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        worker = _ApiWorker("DELETE", f"/api/skills/manage/{name}", None, self._token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    # ── Toggle ───────────────────────────────────────────────

    def _toggle_skill(self, name: str, enable: bool) -> None:
        worker = _ApiWorker("POST", f"/api/skills/{name}/toggle", {"enable": enable}, self._token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    # ── File Upload ──────────────────────────────────────────

    def _show_upload_dialog(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择Skill文件",
            "", "Skill文件 (*.md *.zip);;Markdown (*.md);;ZIP压缩包 (*.zip);;所有文件 (*)"
        )
        if not file_path:
            return

        # Show upload info
        filename = Path(file_path).name
        self.upload_info.setText(f"⏳ 正在上传: {filename} ...")
        self.upload_info.setVisible(True)

        worker = _UploadWorker(file_path, self._token)
        worker.token_acquired.connect(lambda t: setattr(self, "_token", t))
        worker.result_ready.connect(self._on_upload_result)
        worker.error_occurred.connect(self._on_upload_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _on_upload_result(self, data: dict) -> None:
        count = data.get("count", 0)
        fmt = data.get("format", "")
        skills = data.get("skills", [])
        errors = data.get("errors", [])

        skill_names = ", ".join(s["name"] for s in skills) if skills else ""
        msg = f"✅ 导入成功: {count} 个Skill ({fmt})"
        if skill_names:
            msg += f"\n  {skill_names}"
        if errors:
            msg += f"\n⚠ 跳过: {len(errors)} 个"
            for e in errors[:3]:
                msg += f"\n  - {e}"

        self.upload_info.setText(msg)
        self.load_skills()

        QMessageBox.information(self, "导入完成", msg)

    def _on_upload_error(self, msg: str) -> None:
        self.upload_info.setText(f"❌ 上传失败: {msg}")
        self.upload_info.setVisible(True)
        QMessageBox.warning(self, "上传失败", msg)

    # ── Error ────────────────────────────────────────────────

    def _on_error(self, msg: str) -> None:
        QMessageBox.warning(self, "操作失败", msg)


# ── Helpers ─────────────────────────────────────────────────────────────────

def _esc(text: str) -> str:
    """Escape HTML special characters for safe display."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
