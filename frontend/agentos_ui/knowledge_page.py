"""RAG 知识库管理页面（KnowledgePage）。

嵌入式 QWidget，用于管理后端 RAG 知识库中的文档：

* **文档列表** — 卡片形式展示标题 / 分类标签 / 来源 / 创建时间 /
  内容预览（前 200 字符），每张卡片可单独删除。
* **添加文档** — 通过对话框输入标题、正文、分类后提交
  （POST /api/knowledge/add）。
* **从 URL 导入** — 对话框输入 URL 与分类
  （POST /api/knowledge/import_url）。
* **从文件导入** — 选择本地文件并输入分类
  （POST /api/knowledge/import_file）。
* **搜索** — 输入查询词后检索相关文档，结果面板按相关度分数展示
  （POST /api/knowledge/search）。
* **分类过滤** — 下拉框按分类筛选列表
  （GET /api/knowledge/list?category=xxx）。

所有 HTTP 调用均使用 ``urllib.request`` 并在 ``threading.Thread`` 中执行，
结果通过 ``_api_done`` 信号交回主线程渲染，避免阻塞 UI。
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)

_API_BASE = "http://127.0.0.1:8765"

# 内容预览最大字符数
_PREVIEW_LEN = 200

# 搜索默认返回数量
_DEFAULT_TOP_K = 5


# ── 文档卡片 ────────────────────────────────────────────────

class DocumentCard(QFrame):
    """单篇知识库文档的卡片展示。

    Signals:
        delete_requested(str): 点击删除按钮时发射，携带 doc_id。
    """

    delete_requested = Signal(str)

    def __init__(self, doc: dict) -> None:
        super().__init__()
        self.setObjectName("docCard")
        self._doc_id = str(doc.get("id") or doc.get("doc_id") or "")
        self._build(doc)
        self._apply_style()

    def _build(self, doc: dict) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        # 第一行：标题 + 分类标签
        top = QHBoxLayout()
        top.setSpacing(8)
        title_text = str(doc.get("title") or "未命名文档")
        title = QLabel(title_text)
        title.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {COLORS['text_primary']};"
        )
        title.setWordWrap(True)
        top.addWidget(title, 1)

        category = str(doc.get("category") or "未分类")
        cat_tag = QLabel(category)
        cat_tag.setStyleSheet(
            f"background-color: {COLORS['accent']}; color: #ffffff;"
            f" border-radius: 8px; padding: 2px 10px; font-size: 11px;"
        )
        top.addWidget(cat_tag)
        layout.addLayout(top)

        # 第二行：来源 + 创建时间
        meta = QHBoxLayout()
        meta.setSpacing(16)
        source = str(doc.get("source") or doc.get("url") or "手动添加")
        source_label = QLabel(f"📎 {source}")
        source_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 11px;"
        )
        source_label.setWordWrap(True)
        meta.addWidget(source_label, 1)

        created = str(doc.get("created_at") or doc.get("created") or "")
        if created:
            created = created[:19]
        time_label = QLabel(f"🕐 {created}")
        time_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 11px;"
        )
        meta.addWidget(time_label)
        layout.addLayout(meta)

        # 内容预览
        content = str(doc.get("content") or "")
        preview = content[:_PREVIEW_LEN]
        if len(content) > _PREVIEW_LEN:
            preview += "…"
        preview_label = QLabel(preview)
        preview_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        preview_label.setWordWrap(True)
        layout.addWidget(preview_label)

        # 删除按钮（右对齐）
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        del_btn = QPushButton("🗑 删除")
        del_btn.setObjectName("danger")
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.clicked.connect(lambda: self.delete_requested.emit(self._doc_id))
        btn_row.addWidget(del_btn)
        layout.addLayout(btn_row)

    def _apply_style(self) -> None:
        self.setStyleSheet(f"""
            QFrame#docCard {{
                background-color: {COLORS['bg_secondary']};
                border: 1px solid {COLORS['border']};
                border-radius: {COLORS['radius']};
            }}
        """)


# ── 搜索结果卡片 ────────────────────────────────────────────

class SearchResultCard(QFrame):
    """单条搜索结果卡片，展示标题、片段与相关度分数。"""

    def __init__(self, item: dict) -> None:
        super().__init__()
        self.setObjectName("resultCard")
        self._build(item)
        self.setStyleSheet(f"""
            QFrame#resultCard {{
                background-color: {COLORS['bg_input']};
                border: 1px solid {COLORS['border']};
                border-left: 3px solid {COLORS['accent']};
                border-radius: 6px;
            }}
        """)

    def _build(self, item: dict) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel(str(item.get("title") or "未命名"))
        title.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {COLORS['text_primary']};"
        )
        top.addWidget(title, 1)

        # 相关度分数
        score = item.get("score")
        score_text = f"{float(score):.2%}" if score is not None else "--"
        score_label = QLabel(f"相关度 {score_text}")
        score_label.setStyleSheet(
            f"color: {COLORS['success']}; font-size: 11px;"
        )
        top.addWidget(score_label)
        layout.addLayout(top)

        snippet = str(
            item.get("content") or item.get("snippet") or item.get("text") or ""
        )
        snippet_label = QLabel(snippet[:_PREVIEW_LEN] + ("…" if len(snippet) > _PREVIEW_LEN else ""))
        snippet_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        snippet_label.setWordWrap(True)
        layout.addWidget(snippet_label)


# ── 添加文档对话框 ──────────────────────────────────────────

class AddDocumentDialog(QDialog):
    """添加文档对话框：标题 / 正文 / 分类。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加文档")
        self.resize(480, 420)
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("输入文档标题")
        form.addRow("标题:", self.title_input)

        self.category_input = QLineEdit()
        self.category_input.setPlaceholderText("如：产品文档 / FAQ / 技术规范")
        form.addRow("分类:", self.category_input)

        layout.addLayout(form)

        content_label = QLabel("正文内容:")
        content_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        layout.addWidget(content_label)

        self.content_input = QTextEdit()
        self.content_input.setPlaceholderText("粘贴或输入文档正文…")
        layout.addWidget(self.content_input, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict:
        """返回对话框收集到的文档数据。"""
        return {
            "title": self.title_input.text().strip() or "未命名文档",
            "content": self.content_input.toPlainText().strip(),
            "category": self.category_input.text().strip() or "未分类",
        }


# ── 导入对话框（URL / 文件通用） ────────────────────────────

class _ImportDialog(QDialog):
    """单行输入 + 分类的导入对话框。"""

    def __init__(
        self,
        title: str,
        label: str,
        placeholder: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 180)
        self._build(label, placeholder)

    def _build(self, label: str, placeholder: str) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        self.value_input = QLineEdit()
        self.value_input.setPlaceholderText(placeholder)
        form.addRow(label, self.value_input)

        self.category_input = QLineEdit()
        self.category_input.setPlaceholderText("可选，默认「未分类」")
        form.addRow("分类:", self.category_input)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("导入")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return (
            self.value_input.text().strip(),
            self.category_input.text().strip() or "未分类",
        )


# ── 知识库主页面 ────────────────────────────────────────────

class KnowledgePage(QWidget):
    """RAG 知识库管理页面。

    Signals:
        _api_done(str, object): 内部信号，工作线程回传 (action, result)。
    """

    _api_done = Signal(str, object)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("KnowledgePage")
        self._token: str = ""
        self._documents: list[dict] = []

        self._setup_ui()
        self._apply_style()
        self._api_done.connect(self._on_api_done)

        # 首次加载文档列表
        QTimer.singleShot(100, self.refresh)

    # ── UI 构建 ────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 头部 ──
        header = QFrame()
        header.setObjectName("headerBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 14, 20, 14)

        title = QLabel("📚 RAG 知识库管理")
        title.setStyleSheet(
            f"font-size: 17px; font-weight: bold; color: {COLORS['text_primary']};"
        )
        header_layout.addWidget(title)
        header_layout.addStretch()

        self.count_label = QLabel("共 0 篇文档")
        self.count_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        header_layout.addWidget(self.count_label)

        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh)
        header_layout.addWidget(self.refresh_btn)
        root.addWidget(header)

        # ── 工具栏 ──
        toolbar = QFrame()
        toolbar.setObjectName("toolbar")
        tb_layout = QHBoxLayout(toolbar)
        tb_layout.setContentsMargins(20, 8, 20, 8)
        tb_layout.setSpacing(8)

        self.add_btn = QPushButton("＋ 添加文档")
        self.add_btn.setObjectName("primary")
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.clicked.connect(self._on_add_doc)
        tb_layout.addWidget(self.add_btn)

        self.import_url_btn = QPushButton("🔗 从URL导入")
        self.import_url_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_url_btn.clicked.connect(self._on_import_url)
        tb_layout.addWidget(self.import_url_btn)

        self.import_file_btn = QPushButton("📁 从文件导入")
        self.import_file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_file_btn.clicked.connect(self._on_import_file)
        tb_layout.addWidget(self.import_file_btn)

        tb_layout.addStretch()

        # 分类过滤
        filter_label = QLabel("分类:")
        filter_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        tb_layout.addWidget(filter_label)
        self.category_combo = QComboBox()
        self.category_combo.setMinimumWidth(140)
        self.category_combo.addItem("全部", "")
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        tb_layout.addWidget(self.category_combo)

        # 搜索框
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("输入搜索关键词…")
        self.search_input.returnPressed.connect(self._on_search)
        tb_layout.addWidget(self.search_input, 1)

        self.search_btn = QPushButton("🔍 搜索")
        self.search_btn.setObjectName("primary")
        self.search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.search_btn.clicked.connect(self._on_search)
        tb_layout.addWidget(self.search_btn)

        root.addWidget(toolbar)

        # ── 搜索结果面板（默认隐藏） ──
        self.search_panel = QFrame()
        self.search_panel.setObjectName("searchPanel")
        sp_layout = QVBoxLayout(self.search_panel)
        sp_layout.setContentsMargins(20, 10, 20, 10)
        sp_layout.setSpacing(8)

        sp_header = QHBoxLayout()
        self.search_title = QLabel("🔎 搜索结果")
        self.search_title.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {COLORS['accent']};"
        )
        sp_header.addWidget(self.search_title)
        sp_header.addStretch()
        self.close_search_btn = QPushButton("✕ 关闭")
        self.close_search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_search_btn.clicked.connect(self._hide_search_panel)
        sp_header.addWidget(self.close_search_btn)
        sp_layout.addLayout(sp_header)

        self.search_results_layout = QVBoxLayout()
        self.search_results_layout.setSpacing(8)
        sp_layout.addLayout(self.search_results_layout)
        self.search_panel.setVisible(False)
        root.addWidget(self.search_panel)

        # ── 文档列表（可滚动） ──
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        list_content = QWidget()
        list_content.setObjectName("docList")
        self.doc_layout = QVBoxLayout(list_content)
        self.doc_layout.setContentsMargins(20, 12, 20, 20)
        self.doc_layout.setSpacing(10)
        self.doc_layout.addStretch()
        scroll.setWidget(list_content)
        root.addWidget(scroll, 1)

    # ── 主题样式 ──────────────────────────────────────────────

    def _apply_style(self) -> None:
        self.setStyleSheet(f"""
            QWidget#KnowledgePage {{
                background-color: {COLORS['bg_primary']};
            }}
            QFrame#headerBar {{
                background-color: {COLORS['bg_secondary']};
                border-bottom: 1px solid {COLORS['border']};
            }}
            QFrame#toolbar {{
                background-color: {COLORS['bg_primary']};
                border-bottom: 1px solid {COLORS['border']};
            }}
            QFrame#searchPanel {{
                background-color: {COLORS['bg_secondary']};
                border-bottom: 1px solid {COLORS['border']};
            }}
            QWidget#docList {{
                background-color: transparent;
            }}
            QScrollArea {{
                border: none;
                background: transparent;
            }}
        """)

    # ── 对外接口 ──────────────────────────────────────────────

    def set_token(self, token: str) -> None:
        """设置后端认证 token。"""
        self._token = token or ""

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
        """在后台线程执行 target(*args)，结果通过 _api_done 信号回传。"""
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

    # ── 请求执行（工作线程内） ───────────────────────────────

    def _do_get(self, path: str) -> dict:
        token = self._resolve_token()
        req = urllib.request.Request(self._url(path, token))
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())

    def _do_post(self, path: str, body: dict) -> dict:
        token = self._resolve_token()
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self._url(path, token),
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())

    def _do_delete_with_body(self, path: str, body: dict) -> dict:
        token = self._resolve_token()
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self._url(path, token),
            data=data,
            headers={"Content-Type": "application/json"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())

    # ── 刷新文档列表 ──────────────────────────────────────────

    def refresh(self) -> None:
        """重新加载文档列表（按当前选中的分类过滤）。"""
        category = self.category_combo.currentData() or ""
        path = "/api/knowledge/list"
        if category:
            path += f"?category={urllib.parse.quote(category)}"
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("加载中...")
        self._run("list", self._do_get, path)

    def _on_category_changed(self, _index: int) -> None:
        """分类过滤变化时重新加载列表。"""
        self.refresh()

    # ── 添加文档 ──────────────────────────────────────────────

    def _on_add_doc(self) -> None:
        dialog = AddDocumentDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        if not values["content"]:
            QMessageBox.warning(self, "提示", "正文内容不能为空。")
            return
        self.add_btn.setEnabled(False)
        self._run("add", self._do_post, "/api/knowledge/add", values)

    # ── 从 URL 导入 ──────────────────────────────────────────

    def _on_import_url(self) -> None:
        dialog = _ImportDialog(
            "从 URL 导入", "URL:", "https://example.com/article", self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        url, category = dialog.values()
        if not url:
            QMessageBox.warning(self, "提示", "请输入有效的 URL。")
            return
        self.import_url_btn.setEnabled(False)
        self._run(
            "import_url", self._do_post, "/api/knowledge/import_url",
            {"url": url, "category": category},
        )

    # ── 从文件导入 ────────────────────────────────────────────

    def _on_import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要导入的文件", "",
            "文档文件 (*.txt *.md *.pdf *.docx *.html);;所有文件 (*)",
        )
        if not path:
            return
        dialog = _ImportDialog(
            "从文件导入", "文件路径:", path, self,
        )
        dialog.value_input.setText(path)
        dialog.value_input.setReadOnly(True)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        _, category = dialog.values()
        self.import_file_btn.setEnabled(False)
        self._run(
            "import_file", self._do_post, "/api/knowledge/import_file",
            {"file_path": path, "category": category},
        )

    # ── 搜索 ──────────────────────────────────────────────────

    def _on_search(self) -> None:
        query = self.search_input.text().strip()
        if not query:
            QMessageBox.information(self, "提示", "请输入搜索关键词。")
            return
        self.search_btn.setEnabled(False)
        self.search_btn.setText("搜索中...")
        self._run(
            "search", self._do_post, "/api/knowledge/search",
            {"query": query, "top_k": _DEFAULT_TOP_K},
        )

    def _hide_search_panel(self) -> None:
        self.search_panel.setVisible(False)

    # ── 删除文档 ──────────────────────────────────────────────

    def _delete_doc(self, doc_id: str) -> None:
        """删除指定文档（带确认）。"""
        if not doc_id:
            return
        reply = QMessageBox.question(
            self, "确认删除",
            f"确定要删除该文档吗？\nID: {doc_id}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._run(
            "delete", self._do_delete_with_body,
            "/api/knowledge/delete", {"doc_id": doc_id},
        )

    # ── 结果回调（主线程） ───────────────────────────────────

    def _on_api_done(self, action: str, result: object) -> None:
        """分发工作线程回传的结果（在主线程执行）。"""
        if action == "list":
            self._handle_list(result)
        elif action == "add":
            self.add_btn.setEnabled(True)
            self._handle_mutation(result, "添加文档")
        elif action == "import_url":
            self.import_url_btn.setEnabled(True)
            self._handle_mutation(result, "从 URL 导入")
        elif action == "import_file":
            self.import_file_btn.setEnabled(True)
            self._handle_mutation(result, "从文件导入")
        elif action == "search":
            self.search_btn.setEnabled(True)
            self.search_btn.setText("🔍 搜索")
            self._handle_search(result)
        elif action == "delete":
            self._handle_delete(result)

    # ── 渲染 ──────────────────────────────────────────────────

    def _handle_list(self, result: object) -> None:
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("🔄 刷新")
        if isinstance(result, dict) and result.get("_error"):
            self.count_label.setText(f"加载失败: {result['_error']}")
            self.count_label.setStyleSheet(f"color: {COLORS['error']}; font-size: 12px;")
            self._render_documents([])
            return
        # 兼容 {documents: [...]} 或直接 [...]
        if isinstance(result, list):
            docs = result
        elif isinstance(result, dict):
            docs = (
                result.get("documents")
                or result.get("items")
                or result.get("data")
                or []
            )
        else:
            docs = []
        self._documents = docs if isinstance(docs, list) else []
        self._update_category_filter()
        self._render_documents(self._documents)

    def _render_documents(self, docs: list[dict]) -> None:
        """清空并重新渲染文档卡片列表。"""
        self._clear_layout(self.doc_layout)
        if not docs:
            placeholder = QLabel("暂无文档，点击「添加文档」开始构建知识库。")
            placeholder.setStyleSheet(
                f"color: {COLORS['text_secondary']}; font-size: 13px;"
                f" padding: 30px;"
            )
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.doc_layout.addWidget(placeholder)
        else:
            for doc in docs:
                card = DocumentCard(doc)
                card.delete_requested.connect(self._delete_doc)
                self.doc_layout.addWidget(card)
        self.doc_layout.addStretch()
        self.count_label.setText(f"共 {len(docs)} 篇文档")
        self.count_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )

    def _update_category_filter(self) -> None:
        """根据当前文档列表更新分类过滤下拉框（保留当前选中）。"""
        current = self.category_combo.currentData()
        categories: list[str] = []
        seen: set[str] = set()
        for doc in self._documents:
            cat = str(doc.get("category") or "").strip()
            if cat and cat not in seen:
                seen.add(cat)
                categories.append(cat)
        # 防止重建时触发 refresh 回环
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem("全部", "")
        for cat in categories:
            self.category_combo.addItem(cat, cat)
        # 恢复选中
        idx = self.category_combo.findData(current or "")
        if idx >= 0:
            self.category_combo.setCurrentIndex(idx)
        self.category_combo.blockSignals(False)

    def _handle_search(self, result: object) -> None:
        self._clear_layout(self.search_results_layout)
        if isinstance(result, dict) and result.get("_error"):
            label = QLabel(f"搜索失败: {result['_error']}")
            label.setStyleSheet(f"color: {COLORS['error']}; font-size: 12px;")
            self.search_results_layout.addWidget(label)
            self.search_panel.setVisible(True)
            return
        # 兼容 {results: [...]} 或直接 [...]
        if isinstance(result, list):
            results = result
        elif isinstance(result, dict):
            results = (
                result.get("results")
                or result.get("matches")
                or result.get("data")
                or []
            )
        else:
            results = []
        results = results if isinstance(results, list) else []

        query = self.search_input.text().strip()
        self.search_title.setText(
            f"🔎 搜索结果（“{query}” — 共 {len(results)} 条）"
        )
        if not results:
            label = QLabel("未找到相关文档。")
            label.setStyleSheet(
                f"color: {COLORS['text_secondary']}; font-size: 12px;"
                f" padding: 10px;"
            )
            self.search_results_layout.addWidget(label)
        else:
            for item in results:
                self.search_results_layout.addWidget(SearchResultCard(item))
        self.search_results_layout.addStretch()
        self.search_panel.setVisible(True)

    def _handle_mutation(self, result: object, label: str) -> None:
        if isinstance(result, dict) and result.get("_error"):
            QMessageBox.warning(self, f"{label}失败", str(result["_error"]))
            return
        QMessageBox.information(self, "成功", f"{label}成功。")
        self.refresh()

    def _handle_delete(self, result: object) -> None:
        if isinstance(result, dict) and result.get("_error"):
            QMessageBox.warning(self, "删除失败", str(result["_error"]))
            return
        QMessageBox.information(self, "已删除", "文档已删除。")
        self.refresh()

    # ── 工具方法 ──────────────────────────────────────────────

    @staticmethod
    def _clear_layout(layout: object) -> None:
        """清空布局中的所有子项（含 widget 与子布局）。"""
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            else:
                sub = item.layout()
                if sub is not None:
                    KnowledgePage._clear_layout(sub)
