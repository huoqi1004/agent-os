"""控制台主页面（Dashboard）。

展示登录后的总览信息：
1. 欢迎头部（用户名 + 当前时间）
2. 统计卡片行：总任务数 / 技能数 / 成功率 / 活跃智能体
   数据来源：``/api/stats`` 与 ``/api/agents/status``
3. 行情概览：``/api/finance/market`` 的主要指数（上证、深证、创业板）
4. 快捷操作网格：新建任务 / 查看行情 / 写文章 / 找外包，
   点击后通过 ``navigate_to`` 信号携带目标页面名称向外发射。
5. 最近历史：``/api/history?limit=5`` 的最近任务卡片。

所有 HTTP 调用均使用 urllib.request 并在独立线程中执行，避免阻塞 UI；
结果通过 Qt 信号交回主线程渲染。
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from agentos_ui.theme import COLORS
from agentos_ui.history_panel import TaskCard

logger = logging.getLogger(__name__)

# 后端 API 基地址
_API_BASE = "http://127.0.0.1:8765"

# 各数据接口的路径与对应的回传 key
_FETCHES = (
    ("/api/stats", "stats"),
    ("/api/agents/status", "agents"),
    ("/api/finance/market", "market"),
    ("/api/history?limit=5", "history"),
)

# 快捷操作配置：(按钮文字, 图标, 目标页面名称)
_QUICK_ACTIONS = (
    ("新建任务", "✨", "task"),
    ("查看行情", "📈", "market"),
    ("写文章", "✍️", "content"),
    ("找外包", "🤝", "outsourcing"),
)


class StatCard(QFrame):
    """单张统计卡片：图标 + 标题 + 数值。"""

    def __init__(self, icon: str, title: str, accent_color: str) -> None:
        super().__init__()
        self.setObjectName("statCard")
        self._accent = accent_color
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)

        # 顶部：图标 + 标题
        top = QHBoxLayout()
        top.setSpacing(8)
        self.icon_label = QLabel(icon)
        self.icon_label.setStyleSheet("font-size: 18px;")
        top.addWidget(self.icon_label)
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        top.addWidget(self.title_label)
        top.addStretch()
        layout.addLayout(top)

        # 数值
        self.value_label = QLabel("--")
        self.value_label.setStyleSheet(
            f"font-size: 26px; font-weight: bold; color: {accent_color};"
        )
        layout.addWidget(self.value_label)

        self.setStyleSheet(f"""
            QFrame#statCard {{
                background-color: {COLORS['bg_secondary']};
                border: 1px solid {COLORS['border']};
                border-radius: {COLORS['radius']};
            }}
        """)

    def set_value(self, value: str) -> None:
        """更新卡片数值。"""
        self.value_label.setText(value)


class IndexCard(QFrame):
    """单个指数卡片：名称 + 价格 + 涨跌幅。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("indexCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        self.name_label = QLabel("--")
        self.name_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        layout.addWidget(self.name_label)

        self.price_label = QLabel("--")
        self.price_label.setStyleSheet(
            f"font-size: 18px; font-weight: bold; color: {COLORS['text_primary']};"
        )
        layout.addWidget(self.price_label)

        self.change_label = QLabel("--")
        self.change_label.setStyleSheet("font-size: 12px;")
        layout.addWidget(self.change_label)

        self.setStyleSheet(f"""
            QFrame#indexCard {{
                background-color: {COLORS['bg_input']};
                border: 1px solid {COLORS['border']};
                border-radius: 6px;
            }}
        """)

    def set_data(self, name: str, price: float, change_pct: float) -> None:
        """填充指数数据并按涨跌着色。"""
        self.name_label.setText(name)
        self.price_label.setText(f"{price:.2f}")
        up = change_pct >= 0
        color = COLORS["success"] if up else COLORS["error"]
        arrow = "▲" if up else "▼"
        self.change_label.setText(f"{arrow} {change_pct:+.2f}%")
        self.change_label.setStyleSheet(f"color: {color}; font-size: 12px;")


class DashboardPage(QWidget):
    """控制台主页面。

    Signals:
        navigate_to(str): 快捷操作点击后发射，携带目标页面名称。
        _fetch_done(str, object): 内部信号，工作线程回传 (key, data)。
    """

    navigate_to = Signal(str)
    _fetch_done = Signal(str, object)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("DashboardPage")
        # 状态
        self._username: str = "用户"
        self._user_data: dict = {}
        self._local_token: str = ""
        self._pending: int = 0  # 待完成的请求数（用于控制刷新按钮状态）
        self._episodes: list[dict] = []  # 缓存最近历史，供计算成功率

        # 时钟：每秒更新欢迎栏时间
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._update_clock)
        self._clock.start(1000)

        self._setup_ui()
        self._apply_style()
        # 连接内部信号 -> 主线程回调
        self._fetch_done.connect(self._on_fetch_done)

        # 首次加载数据（后台线程，不阻塞 UI）
        QTimer.singleShot(100, self.refresh)

    # ── UI 构建 ────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        """搭建整体界面。"""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 顶部头部栏 ──
        header = QFrame()
        header.setObjectName("headerBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 14, 20, 14)

        self.welcome_label = QLabel("欢迎回来，用户")
        self.welcome_label.setStyleSheet(
            f"font-size: 16px; font-weight: bold; color: {COLORS['text_primary']};"
        )
        header_layout.addWidget(self.welcome_label)

        self.time_label = QLabel("")
        self.time_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        header_layout.addWidget(self.time_label)
        header_layout.addStretch()

        self.status_label = QLabel("")
        self.status_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        header_layout.addWidget(self.status_label)

        self.refresh_btn = QPushButton("🔄 刷新")
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh)
        header_layout.addWidget(self.refresh_btn)

        root.addWidget(header)

        # ── 可滚动内容区 ──
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("dashboardContent")
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(20, 16, 20, 20)
        self.content_layout.setSpacing(18)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        # 各区块
        self._build_stats_section()
        self._build_market_section()
        self._build_quick_actions_section()
        self._build_history_section()

        self.content_layout.addStretch()

        # 初始化时钟显示
        self._update_clock()

    def _build_stats_section(self) -> None:
        """构建统计卡片区块（4 列网格）。"""
        section, body = self._make_section("📊 数据概览")
        grid = QGridLayout()
        grid.setSpacing(12)
        body.addLayout(grid)

        # 创建 4 张统计卡片
        self.card_tasks = StatCard("📋", "总任务数", COLORS["accent"])
        self.card_skills = StatCard("🧩", "技能数", COLORS["success"])
        self.card_success = StatCard("✅", "成功率", COLORS["warning"])
        self.card_agents = StatCard("🤖", "活跃智能体", "#c084fc")

        cards = (
            self.card_tasks, self.card_skills,
            self.card_success, self.card_agents,
        )
        for i, card in enumerate(cards):
            grid.addWidget(card, 0, i)
        # 让各列均分宽度
        for i in range(4):
            grid.setColumnStretch(i, 1)

        self.content_layout.addWidget(section)

    def _build_market_section(self) -> None:
        """构建行情概览区块。"""
        section, body = self._make_section("📈 行情概览")
        self.market_row = QHBoxLayout()
        self.market_row.setSpacing(10)
        body.addLayout(self.market_row)
        self.content_layout.addWidget(section)

    def _build_quick_actions_section(self) -> None:
        """构建快捷操作网格（2x2）。"""
        section, body = self._make_section("⚡ 快捷操作")
        grid = QGridLayout()
        grid.setSpacing(12)
        body.addLayout(grid)

        for idx, (text, icon, page) in enumerate(_QUICK_ACTIONS):
            btn = self._make_quick_button(icon, text)
            # 使用默认参数捕获循环变量，避免闭包陷阱
            btn.clicked.connect(
                lambda _=False, p=page: self.navigate_to.emit(p)
            )
            row, col = divmod(idx, 2)
            grid.addWidget(btn, row, col)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self.content_layout.addWidget(section)

    def _build_history_section(self) -> None:
        """构建最近历史区块。"""
        section, body = self._make_section("🕘 最近历史")
        self.history_layout = QVBoxLayout()
        self.history_layout.setSpacing(8)
        body.addLayout(self.history_layout)
        self.content_layout.addWidget(section)

    # ── 区块/控件工厂方法 ────────────────────────────────────

    def _make_section(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        """创建带标题的区块容器，返回 (区块frame, 内容布局)。"""
        frame = QFrame()
        frame.setObjectName("section")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        heading = QLabel(title)
        heading.setStyleSheet(
            f"font-size: 15px; font-weight: bold; color: {COLORS['text_primary']};"
        )
        layout.addWidget(heading)

        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(body)
        return frame, body

    @staticmethod
    def _make_quick_button(icon: str, text: str) -> QPushButton:
        """创建快捷操作按钮（图标 + 文本，纵向排列）。"""
        btn = QPushButton(f"{icon}\n{text}")
        btn.setObjectName("quickAction")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setMinimumHeight(72)
        btn.setStyleSheet(f"""
            QPushButton#quickAction {{
                background-color: {COLORS['bg_secondary']};
                color: {COLORS['text_primary']};
                border: 1px solid {COLORS['border']};
                border-radius: {COLORS['radius']};
                font-size: 14px;
                font-weight: bold;
                padding: 12px;
            }}
            QPushButton#quickAction:hover {{
                background-color: {COLORS['bg_input']};
                border-color: {COLORS['accent']};
                color: {COLORS['accent']};
            }}
            QPushButton#quickAction:pressed {{
                background-color: {COLORS['accent']};
                color: #ffffff;
            }}
        """)
        return btn

    # ── 主题样式 ──────────────────────────────────────────────

    def _apply_style(self) -> None:
        """应用整体深色主题样式。"""
        self.setStyleSheet(f"""
            QWidget#DashboardPage {{
                background-color: {COLORS['bg_primary']};
            }}
            QWidget#dashboardContent {{
                background-color: {COLORS['bg_primary']};
            }}
            QFrame#headerBar {{
                background-color: {COLORS['bg_secondary']};
                border-bottom: 1px solid {COLORS['border']};
            }}
            QFrame#section {{
                background-color: transparent;
            }}
            QScrollArea {{
                border: none;
                background: transparent;
            }}
        """)

    # ── 对外接口 ──────────────────────────────────────────────

    def set_user_data(self, user_data: dict) -> None:
        """设置当前登录用户数据并更新欢迎栏。"""
        self._user_data = user_data or {}
        # 优先显示 display_name，其次 username
        self._username = (
            self._user_data.get("display_name")
            or self._user_data.get("username")
            or "用户"
        )
        self.welcome_label.setText(f"欢迎回来，{self._username}")

    # ── 时钟 ──────────────────────────────────────────────────

    def _update_clock(self) -> None:
        """更新欢迎栏中的当前时间。"""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.time_label.setText(now)

    # ── 数据刷新 ──────────────────────────────────────────────

    def refresh(self) -> None:
        """重新加载所有数据（先取本地 token，再并发拉取各接口）。"""
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("刷新中...")
        self.status_label.setText("正在加载数据...")
        self.status_label.setStyleSheet(
            f"color: {COLORS['warning']}; font-size: 12px;"
        )
        # 启动 token 获取线程
        threading.Thread(target=self._fetch_token_thread, daemon=True).start()

    def _fetch_token_thread(self) -> None:
        """工作线程：获取本地 token，成功后并发拉取各数据接口。"""
        try:
            req = urllib.request.Request(f"{_API_BASE}/api/auth/token")
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read())
            token = data.get("token", "")
            self._local_token = token
            # 记录待完成请求数
            self._pending = len(_FETCHES)
            # 并发拉取各数据接口
            for path, key in _FETCHES:
                threading.Thread(
                    target=self._fetch_data_thread,
                    args=(path, key, token),
                    daemon=True,
                ).start()
        except Exception as exc:  # noqa: BLE001
            logger.warning("获取 token 失败: %s", exc)
            self._fetch_done.emit("token_error", str(exc))

    def _fetch_data_thread(self, path: str, key: str, token: str) -> None:
        """工作线程：拉取单个数据接口，结果通过信号回传主线程。"""
        try:
            sep = "&" if "?" in path else "?"
            url = f"{_API_BASE}{path}{sep}token={token}"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
            self._fetch_done.emit(key, data)
        except Exception as exc:  # noqa: BLE001
            logger.warning("拉取 %s 失败: %s", key, exc)
            self._fetch_done.emit(key, {"_error": str(exc)})

    # ── 结果回调（主线程） ───────────────────────────────────

    def _on_fetch_done(self, key: str, data: object) -> None:
        """处理工作线程回传的数据（在主线程执行）。"""
        if key == "token_error":
            # token 获取失败：直接结束刷新
            self._pending = 0
            self._finish_refresh(False, f"后端连接失败: {data}")
            return

        # 分发到对应的更新方法
        if isinstance(data, dict) and data.get("_error"):
            # 单个接口失败：用错误数据交给对应方法做降级显示
            pass

        if key == "stats":
            self._update_stats(data if isinstance(data, dict) else {})
        elif key == "agents":
            self._update_agents(data if isinstance(data, dict) else {})
        elif key == "market":
            self._update_market(data if isinstance(data, dict) else {})
        elif key == "history":
            self._update_history(data if isinstance(data, dict) else {})

        # 递减待完成计数
        if self._pending > 0:
            self._pending -= 1
            if self._pending == 0:
                self._finish_refresh(True)

    def _finish_refresh(self, success: bool, message: str = "") -> None:
        """刷新结束：恢复按钮状态并显示结果提示。"""
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("🔄 刷新")
        if success:
            self.status_label.setText("已更新")
            self.status_label.setStyleSheet(
                f"color: {COLORS['success']}; font-size: 12px;"
            )
        else:
            self.status_label.setText(message or "刷新失败")
            self.status_label.setStyleSheet(
                f"color: {COLORS['error']}; font-size: 12px;"
            )

    # ── 各区块更新 ────────────────────────────────────────────

    def _update_stats(self, stats: dict) -> None:
        """更新统计卡片：总任务数、技能数。"""
        if stats.get("_error"):
            self.card_tasks.set_value("--")
            self.card_skills.set_value("--")
            return
        # 总任务数：优先取追踪总数，回退到情景记忆条数
        tracer_stats = stats.get("tracer_stats", {}) or {}
        total_tasks = tracer_stats.get("total_traces", 0)
        if not total_tasks:
            mem_stats = stats.get("memory_stats", {}) or {}
            total_tasks = mem_stats.get("episodic_count", 0)
        self.card_tasks.set_value(str(total_tasks))

        # 技能数
        skills_count = stats.get("skills_count", 0)
        self.card_skills.set_value(str(skills_count))

    def _update_agents(self, agents: dict) -> None:
        """更新活跃智能体卡片。"""
        if agents.get("_error"):
            self.card_agents.set_value("--")
            return
        active = self._count_active_agents(agents)
        self.card_agents.set_value(f"{active} / 3")

    @staticmethod
    def _count_active_agents(agents: dict) -> int:
        """统计处于活跃状态的智能体数量（planner/executor/reviewer）。"""
        count = 0
        for key in ("planner", "executor", "reviewer"):
            info = agents.get(key, {}) or {}
            state = str(info.get("state", "")).lower()
            if state in ("active", "running", "executing"):
                count += 1
        return count

    def _update_market(self, market: dict) -> None:
        """更新行情概览：渲染主要指数卡片。"""
        # 清空旧卡片
        self._clear_layout(self.market_row)

        if market.get("_error") or not market:
            placeholder = QLabel("暂无行情数据")
            placeholder.setStyleSheet(
                f"color: {COLORS['text_secondary']}; font-size: 12px;"
            )
            self.market_row.addWidget(placeholder)
            self.market_row.addStretch()
            return

        indices = market.get("indices", []) or []
        # 优先展示 A 股三大指数，其余按返回顺序补充
        priority_names = ("上证指数", "深证成指", "创业板指")
        ordered: list[dict] = []
        for name in priority_names:
            for item in indices:
                if item.get("name") == name:
                    ordered.append(item)
                    break
        # 补充其余指数（去重）
        for item in indices:
            if item not in ordered:
                ordered.append(item)

        # 最多展示 6 个，避免横向溢出
        for item in ordered[:6]:
            card = IndexCard()
            card.set_data(
                item.get("name", "--"),
                float(item.get("price", 0) or 0),
                float(item.get("change_pct", 0) or 0),
            )
            self.market_row.addWidget(card)
        self.market_row.addStretch()

    def _update_history(self, history: dict) -> None:
        """更新最近历史，并据其计算成功率。"""
        # 清空旧卡片
        self._clear_layout(self.history_layout)

        episodes = []
        if not history.get("_error"):
            episodes = history.get("episodes", []) or []
        self._episodes = episodes

        # 计算并更新成功率
        self._update_success_rate()

        if not episodes:
            placeholder = QLabel("暂无历史记录")
            placeholder.setStyleSheet(
                f"color: {COLORS['text_secondary']}; font-size: 12px;"
            )
            self.history_layout.addWidget(placeholder)
            return

        for ep in episodes:
            card = TaskCard(ep)
            self.history_layout.addWidget(card)

    def _update_success_rate(self) -> None:
        """根据缓存的最近历史计算成功率并更新卡片。"""
        if not self._episodes:
            self.card_success.set_value("--")
            return
        success_count = sum(1 for e in self._episodes if e.get("success"))
        rate = success_count / len(self._episodes) * 100
        self.card_success.set_value(f"{rate:.0f}%")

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
                    DashboardPage._clear_layout(sub)
