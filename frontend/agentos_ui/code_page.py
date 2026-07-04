"""Code Page — Vibe Coding workbench.

An independent sidebar page for code operations:
- Project tree browser (left panel)
- Code viewer/editor (center)
- Command terminal (bottom)
- Vibe Coding chat panel (right)

Provides direct file operations + autonomous vibe coding mode.
"""

from __future__ import annotations

import json
import logging
import urllib.request
import urllib.error
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSplitter, QTextEdit,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    QPlainTextEdit, QTabWidget, QProgressBar,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)
_API_BASE = "http://127.0.0.1:8765"


# ── API Workers ─────────────────────────────────────────────────────────────

class _ApiWorker(QThread):
    result_ready = Signal(dict)
    error_occurred = Signal(str)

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

    def run(self) -> None:
        # Ensure token
        if not self._token:
            try:
                req = urllib.request.Request(f"{_API_BASE}/api/auth/token")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self._token = json.loads(resp.read()).get("token", "")
            except Exception:
                pass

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
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                self.result_ready.emit(result)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")
                data = json.loads(body)
                msg = str(data.get("detail") or data.get("error") or body)
            except Exception:
                msg = str(exc)
            self.error_occurred.emit(f"HTTP {exc.code}: {msg}")
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class _VibeCodingWorker(QThread):
    """Run a vibe coding task in the background."""
    result_ready = Signal(dict)
    error_occurred = Signal(str)
    progress_update = Signal(str)

    def __init__(self, request: str, project_root: str, token: str = "") -> None:
        super().__init__()
        self._request = request
        self._project_root = project_root
        self._token = token

    def run(self) -> None:
        if not self._token:
            try:
                req = urllib.request.Request(f"{_API_BASE}/api/auth/token")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self._token = json.loads(resp.read()).get("token", "")
            except Exception:
                pass

        self.progress_update.emit("🚀 Starting vibe coding session...")
        try:
            body = json.dumps({
                "request": self._request,
                "project_root": self._project_root,
            }).encode("utf-8")
            url = f"{_API_BASE}/api/vibe-coding/execute?token={self._token}"
            req = urllib.request.Request(
                url, data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            self.progress_update.emit("⏳ Agent is analyzing, editing, and testing...")
            with urllib.request.urlopen(req, timeout=300) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                self.result_ready.emit(result)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")
                msg = str(json.loads(body).get("detail", body))
            except Exception:
                msg = str(exc)
            self.error_occurred.emit(msg)
        except Exception as exc:
            self.error_occurred.emit(str(exc))


# ── Code Page ───────────────────────────────────────────────────────────────

class CodePage(QWidget):
    """Vibe Coding workbench page."""

    def __init__(self) -> None:
        super().__init__()
        self._token = ""
        self._project_root = ""
        self._active_workers: list[QThread] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Top bar
        top_bar = self._build_top_bar()
        layout.addWidget(top_bar)

        # Main splitter: tree | center(tab: editor + terminal) | vibe panel
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: project tree
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("📁 Project Files")
        self.tree.setStyleSheet(
            f"QTreeWidget {{ background: {COLORS['bg_secondary']};"
            f" border: none; font-size: 12px; }}"
            f" QTreeWidget::item:hover {{ background: {COLORS['bg_input']}; }}"
        )
        self.tree.itemDoubleClicked.connect(self._on_tree_item_clicked)
        splitter.addWidget(self.tree)

        # Center: tabbed (code viewer + terminal)
        center_tabs = QTabWidget()
        center_tabs.setStyleSheet(
            f"QTabWidget::pane {{ border: 1px solid {COLORS['border']}; }}"
            f" QTabBar::tab {{ background: {COLORS['bg_secondary']};"
            f" color: {COLORS['text_secondary']}; padding: 6px 12px; }}"
            f" QTabBar::tab:selected {{ background: {COLORS['bg_input']};"
            f" color: {COLORS['text_primary']}; }}"
        )

        # Code viewer
        self.code_viewer = QPlainTextEdit()
        self.code_viewer.setReadOnly(True)
        self.code_viewer.setStyleSheet(
            f"QPlainTextEdit {{ background: {COLORS.get('bg_input', '#1e1e2e')};"
            f" color: {COLORS['text_primary']}; font-family: 'Cascadia Code', 'Consolas', monospace;"
            f" font-size: 13px; border: none; }}"
        )
        self.code_viewer.setPlaceholderText("Select a file from the tree to view its content...")
        center_tabs.addTab(self.code_viewer, "📄 Code Viewer")

        # Terminal
        self.terminal = QPlainTextEdit()
        self.terminal.setReadOnly(True)
        self.terminal.setStyleSheet(
            f"QPlainTextEdit {{ background: #0c0c0c; color: #00ff00;"
            f" font-family: 'Cascadia Code', 'Consolas', monospace;"
            f" font-size: 12px; border: none; }}"
        )
        self.terminal.setPlaceholderText("$ Run commands here...")
        center_tabs.addTab(self.terminal, "💻 Terminal")

        # Command input
        cmd_widget = QWidget()
        cmd_layout = QVBoxLayout(cmd_widget)
        cmd_layout.setContentsMargins(4, 4, 4, 4)
        cmd_layout.setSpacing(4)

        self.cmd_input = QLineEdit()
        self.cmd_input.setPlaceholderText("$ Enter command and press Enter...")
        self.cmd_input.setStyleSheet(
            f"QLineEdit {{ background: {COLORS.get('bg_input', '#1e1e2e')};"
            f" color: #00ff00; font-family: 'Cascadia Code', 'Consolas', monospace;"
            f" font-size: 13px; border: 1px solid {COLORS['border']};"
            f" padding: 4px 8px; border-radius: 4px; }}"
        )
        self.cmd_input.returnPressed.connect(self._run_command)
        cmd_layout.addWidget(self.cmd_input)
        cmd_layout.addWidget(self.terminal, stretch=1)

        center_tabs.addTab(cmd_widget, "⌨️ Command")
        splitter.addWidget(center_tabs)

        # Right: Vibe Coding panel
        vibe_widget = self._build_vibe_panel()
        splitter.addWidget(vibe_widget)

        splitter.setSizes([200, 500, 300])
        splitter.setStyleSheet(
            f"QSplitter::handle {{ background: {COLORS['border']}; }}"
            f" QSplitter::handle:horizontal {{ width: 2px; }}"
        )
        layout.addWidget(splitter, stretch=1)

        # Bottom status bar
        self.status_bar = QLabel("Ready")
        self.status_bar.setStyleSheet(
            f"background: {COLORS['bg_secondary']}; color: {COLORS['text_secondary']};"
            f" padding: 4px 12px; font-size: 11px;"
            f" border-top: 1px solid {COLORS['border']};"
        )
        layout.addWidget(self.status_bar)

    def _build_top_bar(self) -> QWidget:
        """Build the top toolbar."""
        widget = QWidget()
        widget.setStyleSheet(
            f"background: {COLORS['bg_secondary']};"
            f" border-bottom: 1px solid {COLORS['border']};"
        )
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        title = QLabel("💻 Vibe Coding")
        title.setStyleSheet(
            f"color: {COLORS['accent']}; font-size: 16px; font-weight: 700;"
        )
        layout.addWidget(title)

        layout.addStretch(1)

        # Project root selector
        layout.addWidget(QLabel("Project:"))
        self.root_input = QLineEdit()
        self.root_input.setPlaceholderText("Select project directory...")
        self.root_input.setStyleSheet(
            f"QLineEdit {{ background: {COLORS.get('bg_input', '#1e1e2e')};"
            f" color: {COLORS['text_primary']}; border: 1px solid {COLORS['border']};"
            f" padding: 4px 8px; border-radius: 4px; min-width: 250px; }}"
        )
        self.root_input.setText("e:\\agent-os")
        self.root_input.textChanged.connect(self._on_root_changed)
        layout.addWidget(self.root_input)

        browse_btn = QPushButton("📂 Browse")
        browse_btn.clicked.connect(self._browse_project)
        layout.addWidget(browse_btn)

        load_btn = QPushButton("🔄 Load")
        load_btn.clicked.connect(self._load_project)
        layout.addWidget(load_btn)

        return widget

    def _build_vibe_panel(self) -> QWidget:
        """Build the Vibe Coding chat panel."""
        widget = QWidget()
        widget.setStyleSheet(
            f"background: {COLORS['bg_secondary']};"
        )
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # Header
        header = QLabel("🤖 Vibe Coding Agent")
        header.setStyleSheet(
            f"color: {COLORS['accent']}; font-size: 14px; font-weight: 700;"
        )
        layout.addWidget(header)

        desc = QLabel("Describe what you want to build or change. The agent will autonomously read, edit, and verify code.")
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
        layout.addWidget(desc)

        # Output area
        self.vibe_output = QTextEdit()
        self.vibe_output.setReadOnly(True)
        self.vibe_output.setStyleSheet(
            f"QTextEdit {{ background: {COLORS.get('bg_input', '#1e1e2e')};"
            f" color: {COLORS['text_primary']}; border: 1px solid {COLORS['border']};"
            f" border-radius: 4px; font-size: 12px; }}"
        )
        self.vibe_output.setPlaceholderText(
            "Example requests:\n"
            "• Add a new API endpoint for user profiles\n"
            "• Fix the bug in auth_page.py\n"
            "• Refactor the CodeWorker to support async file reads\n"
            "• Add unit tests for the skill_manager\n"
        )
        layout.addWidget(self.vibe_output, stretch=1)

        # Progress bar
        self.vibe_progress = QProgressBar()
        self.vibe_progress.setVisible(False)
        self.vibe_progress.setStyleSheet(
            f"QProgressBar {{ border: 1px solid {COLORS['border']};"
            f" border-radius: 4px; background: {COLORS['bg_input']};"
            f" text-align: center; }}"
            f" QProgressBar::chunk {{ background: {COLORS['accent']}; }}"
        )
        layout.addWidget(self.vibe_progress)

        # Input
        self.vibe_input = QTextEdit()
        self.vibe_input.setPlaceholderText("Describe your coding task...")
        self.vibe_input.setMaximumHeight(80)
        self.vibe_input.setStyleSheet(
            f"QTextEdit {{ background: {COLORS.get('bg_input', '#1e1e2e')};"
            f" color: {COLORS['text_primary']}; border: 1px solid {COLORS['border']};"
            f" border-radius: 4px; font-size: 13px; }}"
        )
        layout.addWidget(self.vibe_input)

        # Button row
        btn_row = QHBoxLayout()
        self.vibe_run_btn = QPushButton("🚀 Execute")
        self.vibe_run_btn.setObjectName("primary")
        self.vibe_run_btn.setStyleSheet(
            f"QPushButton {{ background: {COLORS['accent']}; color: white;"
            f" padding: 8px 16px; border-radius: 4px; font-weight: 600; }}"
            f" QPushButton:hover {{ background: {COLORS.get('accent_hover', '#4a90d9')}; }}"
        )
        self.vibe_run_btn.clicked.connect(self._run_vibe_coding)
        btn_row.addWidget(self.vibe_run_btn)

        self.vibe_clear_btn = QPushButton("🗑️ Clear")
        self.vibe_clear_btn.clicked.connect(self._clear_vibe_output)
        btn_row.addWidget(self.vibe_clear_btn)

        layout.addLayout(btn_row)

        return widget

    # ── Token ────────────────────────────────────────────────

    def set_token(self, token: str) -> None:
        self._token = token
        if token and self.root_input.text():
            self._on_root_changed()
            self._load_project()

    # ── Project management ───────────────────────────────────

    def _on_root_changed(self) -> None:
        self._project_root = self.root_input.text().strip()

    def _browse_project(self) -> None:
        dir_path = QFileDialog.getExistingDirectory(self, "Select Project Directory")
        if dir_path:
            self.root_input.setText(dir_path)
            self._on_root_changed()
            self._load_project()

    def _load_project(self) -> None:
        """Load project tree and set project root on backend."""
        root = self.root_input.text().strip()
        if not root:
            return

        # Set project root on backend
        worker = _ApiWorker("POST", "/api/code/project-root",
                           {"project_root": root}, self._token)
        worker.result_ready.connect(lambda _: self._load_tree(root))
        worker.error_occurred.connect(lambda e: self.status_bar.setText(f"Error: {e}"))
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _load_tree(self, root: str) -> None:
        """Load the project directory tree."""
        self.tree.clear()
        self._append_tree_items(self.tree.invisibleRootItem(), root, 0)

    def _append_tree_items(self, parent: QTreeWidgetItem, dir_path: str, depth: int) -> None:
        """Recursively populate the tree."""
        if depth > 3:  # Limit depth
            return

        try:
            path = Path(dir_path)
            skip = {"__pycache__", "node_modules", ".git", ".venv", "venv",
                    "dist", "build", ".next", "target", ".trae-cn"}

            entries = sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))

            for entry in entries:
                if entry.name in skip or entry.name.startswith("."):
                    continue

                item = QTreeWidgetItem(parent)
                if entry.is_dir():
                    item.setText(0, f"📁 {entry.name}")
                    item.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                    item.setData(0, Qt.ItemDataRole.UserRole + 1, "dir")
                    # Recursively add children
                    self._append_tree_items(item, str(entry), depth + 1)
                else:
                    icon = self._file_icon(entry.suffix)
                    item.setText(0, f"{icon} {entry.name}")
                    item.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                    item.setData(0, Qt.ItemDataRole.UserRole + 1, "file")
        except PermissionError:
            pass

    @staticmethod
    def _file_icon(ext: str) -> str:
        """Get file icon by extension."""
        icons = {
            ".py": "🐍", ".js": "📜", ".ts": "📘", ".tsx": "⚛️",
            ".jsx": "⚛️", ".json": "📋", ".md": "📝", ".txt": "📄",
            ".html": "🌐", ".css": "🎨", ".yml": "⚙️", ".yaml": "⚙️",
            ".toml": "⚙️", ".cfg": "⚙️", ".ini": "⚙️",
            ".sh": "🔧", ".bat": "🔧", ".ps1": "🔧",
            ".sql": "🗄️", ".xml": "📋",
        }
        return icons.get(ext, "📄")

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """Read file when tree item is double-clicked."""
        file_type = item.data(0, Qt.ItemDataRole.UserRole + 1)
        if file_type != "file":
            return

        file_path = item.data(0, Qt.ItemDataRole.UserRole)
        if not file_path:
            return

        self.status_bar.setText(f"Reading: {file_path}...")
        worker = _ApiWorker("POST", "/api/code/execute",
                           {"action": "read_file", "params": {"file_path": file_path}},
                           self._token)
        worker.result_ready.connect(lambda data: self._show_file_content(file_path, data))
        worker.error_occurred.connect(lambda e: self.status_bar.setText(f"Error: {e}"))
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _show_file_content(self, file_path: str, data: dict) -> None:
        """Display file content in the code viewer."""
        if data.get("success"):
            content = data.get("data", {}).get("text", "")
            self.code_viewer.setPlainText(content)
            self.status_bar.setText(f"Loaded: {file_path}")
        else:
            self.status_bar.setText(f"Error: {data.get('error', 'Unknown')}")

    # ── Terminal ─────────────────────────────────────────────

    def _run_command(self) -> None:
        """Run a command from the terminal input."""
        command = self.cmd_input.text().strip()
        if not command:
            return

        self.cmd_input.clear()
        self.terminal.appendPlainText(f"$ {command}")
        self.status_bar.setText(f"Running: {command}...")

        cwd = self._project_root or None
        worker = _ApiWorker("POST", "/api/code/execute",
                           {"action": "run_command",
                            "params": {"command": command, "cwd": cwd, "timeout": 30}},
                           self._token)
        worker.result_ready.connect(lambda data: self._show_command_result(data))
        worker.error_occurred.connect(lambda e: self._show_command_error(e))
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _show_command_result(self, data: dict) -> None:
        if data.get("success"):
            text = data.get("data", {}).get("text", "")
            self.terminal.appendPlainText(text)
            self.terminal.appendPlainText("")
            exit_code = data.get("data", {}).get("exit_code", 0)
            self.status_bar.setText(f"Command completed (exit {exit_code})")
        else:
            error = data.get("error", "Unknown error")
            self.terminal.appendPlainText(f"[ERROR] {error}")
            self.terminal.appendPlainText("")
            self.status_bar.setText("Command failed")

    def _show_command_error(self, error: str) -> None:
        self.terminal.appendPlainText(f"[ERROR] {error}")
        self.terminal.appendPlainText("")
        self.status_bar.setText("Command failed")

    # ── Vibe Coding ──────────────────────────────────────────

    def _run_vibe_coding(self) -> None:
        """Start a vibe coding session."""
        request = self.vibe_input.toPlainText().strip()
        if not request:
            QMessageBox.warning(self, "提示", "请描述你的编码任务")
            return

        if not self._project_root:
            QMessageBox.warning(self, "提示", "请先选择项目目录")
            return

        # Disable button, show progress
        self.vibe_run_btn.setEnabled(False)
        self.vibe_run_btn.setText("⏳ Running...")
        self.vibe_progress.setVisible(True)
        self.vibe_progress.setRange(0, 0)  # Indeterminate
        self.vibe_output.clear()
        self.vibe_output.append(f"🚀 Starting Vibe Coding session...\n")
        self.vibe_output.append(f"📋 Task: {request}\n")
        self.vibe_output.append(f"📁 Project: {self._project_root}\n")
        self.vibe_output.append("─" * 50 + "\n")

        worker = _VibeCodingWorker(request, self._project_root, self._token)
        worker.progress_update.connect(
            lambda msg: self.vibe_output.append(msg + "\n")
        )
        worker.result_ready.connect(self._on_vibe_result)
        worker.error_occurred.connect(self._on_vibe_error)
        self._active_workers.append(worker)
        worker.finished.connect(
            lambda: self._active_workers.remove(worker) if worker in self._active_workers else None
        )
        worker.start()

    def _on_vibe_result(self, data: dict) -> None:
        """Handle vibe coding completion."""
        self.vibe_run_btn.setEnabled(True)
        self.vibe_run_btn.setText("🚀 Execute")
        self.vibe_progress.setVisible(False)

        success = data.get("success", False)
        iterations = data.get("iterations", 0)
        files = data.get("files_changed", [])
        summary = data.get("summary", "")
        error = data.get("error", "")
        results_log = data.get("results_log", [])

        if success:
            self.vibe_output.append("✅ Vibe Coding Complete!\n")
            self.vibe_output.append(f"📊 Iterations: {iterations}\n")
            if summary:
                self.vibe_output.append(f"📝 Summary: {summary}\n")
            if files:
                self.vibe_output.append(f"📁 Files changed ({len(files)}):\n")
                for f in files:
                    self.vibe_output.append(f"   • {f}\n")
        else:
            self.vibe_output.append("❌ Vibe Coding Failed\n")
            if error:
                self.vibe_output.append(f"⚠ Error: {error}\n")

        if results_log:
            self.vibe_output.append("\n📋 Action Log:\n")
            for log in results_log:
                icon = "✅" if log.get("success") else "❌"
                action = log.get("action", "?")
                thought = log.get("thought", "")[:80]
                self.vibe_output.append(f"  {icon} [{action}] {thought}\n")

        self.vibe_output.append("─" * 50)
        self.status_bar.setText("Vibe coding session complete")

        # Reload project tree
        self._load_tree(self._project_root)

    def _on_vibe_error(self, error: str) -> None:
        """Handle vibe coding error."""
        self.vibe_run_btn.setEnabled(True)
        self.vibe_run_btn.setText("🚀 Execute")
        self.vibe_progress.setVisible(False)
        self.vibe_output.append(f"\n❌ Error: {error}\n")
        self.status_bar.setText("Vibe coding failed")

    def _clear_vibe_output(self) -> None:
        self.vibe_output.clear()
        self.vibe_input.clear()
