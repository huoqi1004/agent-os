"""Sub-agent pages for the unified Agent OS frontend.

AgentsPage is a QWidget hosting a QTabWidget with three sub-agent tool tabs:

    Tab 1 - 金融行情 (Finance): stock / crypto / forex quotes, market overview,
            trading signals, and price alerts.
    Tab 2 - 内容创作 (Content): SEO articles, social posts, product
            descriptions, topic ideas, and ad copy.
    Tab 3 - 自由职业 (Freelance): job scanning, rate analysis, client
            discovery, and service pricing.

Every API call targets ``http://127.0.0.1:8765/api/{finance,content,freelance}/*``
and authenticates with ``?token=xxx``. Calls run on background QThread workers
(via urllib.request) so the UI never blocks; a per-feature result box shows a
loading indicator while waiting and renders the response (``text`` field,
``error`` field, or pretty-printed JSON) on completion.

Each tab exposes ``set_token(token)`` to receive the auth token from the host
window, and is wrapped in a scroll area so it works at any window size.
"""

from __future__ import annotations

import html as _html
import json
import logging
import urllib.error
import urllib.request
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QScrollArea, QFormLayout, QSpinBox, QTextEdit,
    QVBoxLayout, QWidget, QTabWidget, QGroupBox, QSlider,
    QAbstractItemView,
)

from agentos_ui.theme import COLORS

logger = logging.getLogger(__name__)

BASE_URL = "http://127.0.0.1:8765"


def _esc(text: Any) -> str:
    """HTML-escape arbitrary text for safe display inside QTextEdit HTML."""
    return _html.escape(str(text))


# Platform option presets (display text -> backend key).
SOCIAL_PLATFORMS: list[tuple[str, str]] = [
    ("小红书", "xiaohongshu"),
    ("微博", "weibo"),
    ("微信公众号", "wechat"),
    ("抖音", "douyin"),
    ("Twitter/X", "twitter"),
    ("LinkedIn", "linkedin"),
    ("Facebook", "facebook"),
]
AD_PLATFORMS: list[tuple[str, str]] = [
    ("小红书", "xiaohongshu"),
    ("微博", "weibo"),
    ("抖音", "douyin"),
    ("Google Ads", "google"),
    ("Facebook", "facebook"),
    ("TikTok", "tiktok"),
]


# ── Background API worker ──────────────────────────────────────────────────

class _ApiWorker(QThread):
    """Runs a single HTTP request off the GUI thread.

    If no auth token is supplied, one is fetched lazily from
    ``/api/auth/token`` before the request is made, so the page also works
    standalone (mirroring ``DashboardPage``). Emits:

    - ``result_ready(dict)`` with the parsed JSON response,
    - ``error_occurred(str)`` with a human readable failure message,
    - ``token_acquired(str)`` when a token is auto-fetched (so the tab can
      cache it for subsequent calls).
    """

    result_ready = Signal(dict)
    error_occurred = Signal(str)
    token_acquired = Signal(str)

    def __init__(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        token: str = "",
    ) -> None:
        super().__init__()
        self._method = method.upper()
        self._path = path
        self._body = body
        self._token = token or ""

    def _build_url(self) -> str:
        sep = "&" if "?" in self._path else "?"
        return f"{BASE_URL}{self._path}{sep}token={self._token}"

    def _ensure_token(self) -> None:
        if self._token:
            return
        try:
            req = urllib.request.Request(f"{BASE_URL}/api/auth/token")
            with urllib.request.urlopen(req, timeout=5) as resp:
                tok = json.loads(resp.read()).get("token", "")
            if tok:
                self._token = tok
                self.token_acquired.emit(tok)
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> None:  # noqa: N802 (Qt naming)
        self._ensure_token()
        url = self._build_url()
        try:
            if self._body is not None:
                data = json.dumps(self._body).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=data,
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
                    # Wrap lists / scalars so the result box can render them.
                    result = {"data": result}
                self.result_ready.emit(result)

        except urllib.error.HTTPError as exc:
            msg = self._read_http_error(exc)
            self.error_occurred.emit(f"HTTP {exc.code}: {msg}")
        except urllib.error.URLError as exc:
            self.error_occurred.emit(f"无法连接服务器: {exc.reason}")
        except Exception as exc:  # noqa: BLE001
            logger.exception("API call failed")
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
        except Exception:  # noqa: BLE001
            return str(exc)


# ── Result display box ─────────────────────────────────────────────────────

class ResultBox(QTextEdit):
    """Read-only dark-styled result display with loading / result / error."""

    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setMinimumHeight(120)
        self.setMaximumHeight(260)
        self.setPlaceholderText("结果将显示在这里…")
        self.setObjectName("resultBox")

    def show_loading(self) -> None:
        self.setHtml(
            f'<div style="color:{COLORS["text_secondary"]};'
            f' font-style:italic;">⏳ 正在处理...</div>'
        )

    def show_result(self, data: Any) -> None:
        if isinstance(data, dict):
            if data.get("text"):
                self.setPlainText(str(data["text"]))
            elif data.get("error"):
                self.setHtml(
                    f'<div style="color:{COLORS["error"]};">错误: '
                    f'{_esc(data["error"])}</div>'
                )
            else:
                self.setPlainText(json.dumps(data, indent=2, ensure_ascii=False))
        elif isinstance(data, list):
            self.setPlainText(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            self.setPlainText(str(data))

    def show_error(self, msg: str) -> None:
        self.setHtml(
            f'<div style="color:{COLORS["error"]};">请求失败: {_esc(msg)}</div>'
        )

    def show_info(self, html_body: str) -> None:
        """Display an arbitrary HTML snippet (used for alerts / summaries)."""
        self.setHtml(html_body)


# ── Feature block (inputs + button + result) ──────────────────────────────

class _FeatureBlock(QFrame):
    """A titled card containing form inputs, an action button, and a result box.

    ``fields`` is a list of dicts:
        {"key": "symbol", "label": "股票代码", "placeholder": "AAPL"}
        {"key": "platform", "label": "平台", "kind": "combo",
         "items": [("小红书","xiaohongshu"), ...]}
    """

    def __init__(
        self,
        title: str,
        fields: list[dict],
        button_text: str,
        extra_buttons: list[str] | None = None,
        result_min_height: int = 120,
    ) -> None:
        super().__init__()
        self.fields: dict[str, QWidget] = {}
        self.extra_buttons: list[QPushButton] = []
        self._build(title, fields, button_text, extra_buttons or [], result_min_height)

    def _build(
        self,
        title: str,
        fields: list[dict],
        button_text: str,
        extra_buttons: list[str],
        result_min_height: int,
    ) -> None:
        self.setStyleSheet(
            f"_FeatureBlock {{ background-color: {COLORS['bg_secondary']};"
            f" border: 1px solid {COLORS['border']}; border-radius: 8px; }}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)

        title_label = QLabel(title)
        title_label.setStyleSheet(
            f"color: {COLORS['accent']}; font-weight: bold; font-size: 13px;"
        )
        lay.addWidget(title_label)

        # Input form
        form = QFormLayout()
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for f in fields:
            key = f["key"]
            label = f.get("label", key)
            kind = f.get("kind", "input")
            if kind == "combo":
                w = QComboBox()
                for item in f.get("items", []):
                    if isinstance(item, (list, tuple)):
                        w.addItem(str(item[0]), item[1])
                    else:
                        w.addItem(str(item))
            else:
                w = QLineEdit()
                w.setPlaceholderText(f.get("placeholder", ""))
            self.fields[key] = w
            form.addRow(label, w)
        lay.addLayout(form)

        # Buttons (right aligned)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.button = QPushButton(button_text)
        self.button.setObjectName("primary")
        btn_row.addWidget(self.button)
        for txt in extra_buttons:
            b = QPushButton(txt)
            btn_row.addWidget(b)
            self.extra_buttons.append(b)
        lay.addLayout(btn_row)

        # Result box
        self.result = ResultBox()
        self.result.setMinimumHeight(result_min_height)
        lay.addWidget(self.result)

    # ── value accessors ──
    def value(self, key: str) -> str:
        w = self.fields.get(key)
        if w is None:
            return ""
        if isinstance(w, QComboBox):
            data = w.currentData()
            return data if data is not None else w.currentText()
        return w.text().strip()

    def set_value(self, key: str, value: str) -> None:
        w = self.fields.get(key)
        if w is None:
            return
        if isinstance(w, QComboBox):
            index = w.findData(value)
            if index >= 0:
                w.setCurrentIndex(index)
            else:
                w.setEditText(value)
        else:
            w.setText(value)


# ── Base tab: scroll area + token + shared API call helper ────────────────

class _BaseTab(QWidget):
    """Shared behaviour for the three sub-agent tabs."""

    def __init__(self) -> None:
        super().__init__()
        self._token: str = ""
        self._workers: list[_ApiWorker] = []
        self._setup_scroll()

    # ── scrollable container ──
    def _setup_scroll(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(14, 14, 14, 14)
        self.content_layout.setSpacing(12)
        self.content_layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _add_header(self, icon: str, text: str) -> None:
        header = QLabel(f"{icon}  {text}")
        header.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-size: 15px;"
            f" font-weight: bold; padding: 2px 0;"
        )
        self._add_widget(header)

    def _add_widget(self, widget: QWidget) -> None:
        self.content_layout.insertWidget(self.content_layout.count() - 1, widget)

    def add_feature(
        self,
        title: str,
        fields: list[dict],
        button_text: str,
        extra_buttons: list[str] | None = None,
        result_min_height: int = 120,
    ) -> _FeatureBlock:
        block = _FeatureBlock(title, fields, button_text, extra_buttons, result_min_height)
        self._add_widget(block)
        return block

    # ── token ──
    def set_token(self, token: str) -> None:
        self._token = token or ""

    # ── API call (non-blocking) ──
    def _call(
        self,
        method: str,
        path: str,
        body: dict | None,
        result_box: ResultBox,
        button: QPushButton,
        on_result=None,
    ) -> None:
        """Fire an API call on a background thread.

        ``path`` is the API path (e.g. ``/api/finance/stock``) without the
        token query parameter; the worker appends it. ``result_box`` shows a
        loading state and is re-enabled on completion. If ``on_result`` is
        provided it receives the parsed dict instead of the default
        ``show_result`` rendering (the box will not be auto-filled).
        """
        button.setEnabled(False)
        result_box.show_loading()
        worker = _ApiWorker(method, path, body, self._token)
        # Cache any token the worker fetched on our behalf.
        worker.token_acquired.connect(self.set_token)

        def _handle_result(data: dict) -> None:
            if on_result is not None:
                on_result(data)
            else:
                result_box.show_result(data)

        worker.result_ready.connect(_handle_result)
        worker.error_occurred.connect(result_box.show_error)
        worker.result_ready.connect(lambda *_: button.setEnabled(True))
        worker.error_occurred.connect(lambda *_: button.setEnabled(True))
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._workers.append(worker)
        worker.start()

    def _cleanup_worker(self, worker: _ApiWorker) -> None:
        try:
            self._workers.remove(worker)
        except ValueError:
            pass
        worker.deleteLater()


# ── Tab 1: 金融行情 (Finance) ─────────────────────────────────────────────

class FinanceTab(_BaseTab):
    """Finance sub-agent tools: quotes, market overview, signals, alerts."""

    def __init__(self) -> None:
        super().__init__()
        self._alerts: list[dict[str, Any]] = []
        self._build_features()

    def _build_features(self) -> None:
        self._add_header("💰", "金融行情")

        # Stock quote
        self.stock = self.add_feature(
            "股票行情",
            [{"key": "symbol", "label": "股票代码", "placeholder": "如 AAPL / SH600519"}],
            "查询",
        )
        self.stock.button.clicked.connect(self._query_stock)

        # Crypto quote
        self.crypto = self.add_feature(
            "加密货币行情",
            [{"key": "symbol", "label": "币种", "placeholder": "如 bitcoin / ethereum"}],
            "查询",
        )
        self.crypto.button.clicked.connect(self._query_crypto)

        # Forex
        self.forex = self.add_feature(
            "外汇汇率",
            [
                {"key": "base", "label": "基础货币", "placeholder": "USD"},
                {"key": "target", "label": "目标货币", "placeholder": "CNY"},
            ],
            "查询",
        )
        self.forex.button.clicked.connect(self._query_forex)

        # Market overview
        self.market = self.add_feature(
            "市场概览",
            [],
            "获取概览",
        )
        self.market.button.clicked.connect(self._query_market)

        # Trading signal
        self.signal = self.add_feature(
            "交易信号",
            [{"key": "symbol", "label": "股票代码", "placeholder": "如 AAPL"}],
            "分析信号",
        )
        self.signal.button.clicked.connect(self._query_signal)

        # Price alert (two buttons)
        self.alert = self.add_feature(
            "价格预警",
            [
                {"key": "symbol", "label": "股票代码", "placeholder": "如 AAPL"},
                {"key": "above", "label": "高于阈值", "placeholder": "可选"},
                {"key": "below", "label": "低于阈值", "placeholder": "可选"},
            ],
            "设置预警",
            extra_buttons=["检查预警"],
        )
        self.alert.button.clicked.connect(self._set_alert)
        self.alert.extra_buttons[0].clicked.connect(self._check_alert)

    # ── handlers ──
    def _query_stock(self) -> None:
        symbol = self.stock.value("symbol")
        if not symbol:
            return
        self._call("POST", "/api/finance/stock", {"symbol": symbol},
                   self.stock.result, self.stock.button)

    def _query_crypto(self) -> None:
        symbol = self.crypto.value("symbol")
        if not symbol:
            return
        self._call("POST", "/api/finance/crypto", {"symbol": symbol},
                   self.crypto.result, self.crypto.button)

    def _query_forex(self) -> None:
        base = self.forex.value("base") or "USD"
        target = self.forex.value("target") or "CNY"
        self._call("POST", "/api/finance/forex",
                   {"base": base, "target": target},
                   self.forex.result, self.forex.button)

    def _query_market(self) -> None:
        self._call("GET", "/api/finance/market", None,
                   self.market.result, self.market.button)

    def _query_signal(self) -> None:
        symbol = self.signal.value("symbol")
        if not symbol:
            return
        self._call("POST", "/api/finance/signal", {"symbol": symbol},
                   self.signal.result, self.signal.button)

    def _set_alert(self) -> None:
        symbol = self.alert.value("symbol")
        if not symbol:
            self.alert.result.show_info(
                f'<div style="color:{COLORS["warning"]};">请输入股票代码</div>'
            )
            return
        above = self.alert.value("above")
        below = self.alert.value("below")
        alert = {
            "symbol": symbol,
            "above": float(above) if above else None,
            "below": float(below) if below else None,
        }
        self._alerts.append(alert)
        self.alert.result.show_info(
            f'<div style="color:{COLORS["success"]};">'
            f"✓ 已设置预警：<b>{_esc(symbol)}</b><br>"
            f"高于：{_esc(above) or '未设置'}　|　低于：{_esc(below) or '未设置'}<br>"
            f"当前共 {len(self._alerts)} 条预警。点击「检查预警」查看状态。"
            f"</div>"
        )

    def _check_alert(self) -> None:
        if not self._alerts:
            self.alert.result.show_info(
                f'<div style="color:{COLORS["warning"]};">'
                f"未设置任何预警，请先点击「设置预警」。</div>"
            )
            return
        # Check the most recently configured alert's symbol.
        target = self._alerts[-1]
        symbol = target["symbol"]
        self._call(
            "POST", "/api/finance/stock", {"symbol": symbol},
            self.alert.result, self.alert.extra_buttons[0],
            on_result=lambda data: self._render_alert_check(target, data),
        )

    def _render_alert_check(self, alert: dict, data: dict) -> None:
        price = self._extract_price(data)
        symbol = alert["symbol"]
        above = alert.get("above")
        below = alert.get("below")
        parts: list[str] = []
        if price is None:
            self.alert.result.show_result(data)
            return
        parts.append(f"<b>{_esc(symbol)}</b> 当前价格：<b>{price}</b>")
        crossed = False
        if above is not None and price >= above:
            parts.append(
                f'<span style="color:{COLORS["error"]};">⚠ 已突破上限 {above}</span>'
            )
            crossed = True
        if below is not None and price <= below:
            parts.append(
                f'<span style="color:{COLORS["error"]};">⚠ 已跌破下限 {below}</span>'
            )
            crossed = True
        if not crossed:
            parts.append(
                f'<span style="color:{COLORS["success"]};">✓ 价格在预警区间内</span>'
            )
        self.alert.result.show_info("<br>".join(parts))

    @staticmethod
    def _extract_price(data: Any) -> float | None:
        """Best-effort extraction of a numeric price from a quote response."""
        if not isinstance(data, dict):
            return None
        for key in ("price", "current_price", "currentPrice", "last_price", "price_usd"):
            if key in data:
                try:
                    return float(data[key])
                except (TypeError, ValueError):
                    pass
        inner = data.get("data") or data.get("quote") or data.get("stock")
        if isinstance(inner, dict):
            for key in ("price", "current_price", "currentPrice", "last", "c"):
                if key in inner:
                    try:
                        return float(inner[key])
                    except (TypeError, ValueError):
                        pass
        return None


# ── Tab 2: 内容创作 (Content) ─────────────────────────────────────────────

class ContentTab(_BaseTab):
    """Content creation sub-agent tools."""

    def __init__(self) -> None:
        super().__init__()
        self._build_features()

    def _build_features(self) -> None:
        self._add_header("✍️", "内容创作")

        self.seo = self.add_feature(
            "SEO 文章",
            [
                {"key": "topic", "label": "主题", "placeholder": "如 人工智能趋势"},
                {"key": "keywords", "label": "关键词", "placeholder": "逗号分隔，如 AI, 趋势, 应用"},
            ],
            "生成文章",
            result_min_height=200,
        )
        self.seo.button.clicked.connect(self._gen_seo)

        self.social = self.add_feature(
            "社交媒体文案",
            [
                {"key": "topic", "label": "主题", "placeholder": "如 新品发布"},
                {"key": "platform", "label": "平台", "kind": "combo",
                 "items": SOCIAL_PLATFORMS},
            ],
            "生成文案",
            result_min_height=200,
        )
        self.social.button.clicked.connect(self._gen_social)

        self.product = self.add_feature(
            "产品描述",
            [
                {"key": "product", "label": "产品名称", "placeholder": "如 无线降噪耳机"},
                {"key": "features", "label": "特点", "placeholder": "如 降噪, 续航长, 蓝牙5.3"},
            ],
            "生成描述",
            result_min_height=200,
        )
        self.product.button.clicked.connect(self._gen_product)

        self.topics = self.add_feature(
            "选题灵感",
            [{"key": "niche", "label": "领域", "placeholder": "如 科技 / 母婴 / 健身"}],
            "生成选题",
            result_min_height=180,
        )
        self.topics.button.clicked.connect(self._gen_topics)

        self.ad = self.add_feature(
            "广告文案",
            [
                {"key": "product", "label": "产品", "placeholder": "如 智能手表"},
                {"key": "platform", "label": "投放平台", "kind": "combo",
                 "items": AD_PLATFORMS},
            ],
            "生成广告",
            result_min_height=200,
        )
        self.ad.button.clicked.connect(self._gen_ad)

    # ── handlers ──
    def _gen_seo(self) -> None:
        topic = self.seo.value("topic")
        if not topic:
            return
        self._call("POST", "/api/content/seo",
                   {"topic": topic, "keywords": self.seo.value("keywords")},
                   self.seo.result, self.seo.button)

    def _gen_social(self) -> None:
        topic = self.social.value("topic")
        if not topic:
            return
        self._call("POST", "/api/content/social",
                   {"topic": topic, "platform": self.social.value("platform")},
                   self.social.result, self.social.button)

    def _gen_product(self) -> None:
        product = self.product.value("product")
        if not product:
            return
        self._call("POST", "/api/content/product",
                   {"product": product, "keywords": self.product.value("features")},
                   self.product.result, self.product.button)

    def _gen_topics(self) -> None:
        niche = self.topics.value("niche")
        if not niche:
            return
        self._call("POST", "/api/content/topics", {"niche": niche},
                   self.topics.result, self.topics.button)

    def _gen_ad(self) -> None:
        product = self.ad.value("product")
        if not product:
            return
        self._call("POST", "/api/content/ad",
                   {"product": product, "platform": self.ad.value("platform")},
                   self.ad.result, self.ad.button)


# ── Tab 3: 自由职业 (Freelance) ────────────────────────────────────────────

class FreelanceTab(_BaseTab):
    """Freelance sub-agent tools: jobs, rates, clients, pricing."""

    def __init__(self) -> None:
        super().__init__()
        self._build_features()

    def _build_features(self) -> None:
        self._add_header("💼", "自由职业")

        self.jobs = self.add_feature(
            "扫描工作机会",
            [{"key": "skills", "label": "技能", "placeholder": "逗号分隔，如 Python, React, 设计"}],
            "扫描",
            result_min_height=200,
        )
        self.jobs.button.clicked.connect(self._scan_jobs)

        self.rate = self.add_feature(
            "市场费率分析",
            [{"key": "skill", "label": "技能", "placeholder": "如 全栈开发"}],
            "分析费率",
            result_min_height=180,
        )
        self.rate.button.clicked.connect(self._analyze_rate)

        self.clients = self.add_feature(
            "寻找客户",
            [
                {"key": "niche", "label": "领域", "placeholder": "如 电商"},
                {"key": "service", "label": "服务", "placeholder": "如 网站开发"},
            ],
            "搜索客户",
            result_min_height=200,
        )
        self.clients.button.clicked.connect(self._find_clients)

        self.price = self.add_feature(
            "服务定价",
            [{"key": "service", "label": "服务", "placeholder": "如 Logo 设计"}],
            "分析定价",
            result_min_height=180,
        )
        self.price.button.clicked.connect(self._price_service)

    # ── handlers ──
    def _scan_jobs(self) -> None:
        skills = self.jobs.value("skills")
        if not skills:
            return
        self._call("POST", "/api/freelance/jobs", {"skills": skills},
                   self.jobs.result, self.jobs.button)

    def _analyze_rate(self) -> None:
        skill = self.rate.value("skill")
        if not skill:
            return
        self._call("POST", "/api/freelance/rate", {"skills": skill},
                   self.rate.result, self.rate.button)

    def _find_clients(self) -> None:
        niche = self.clients.value("niche")
        service = self.clients.value("service")
        if not niche and not service:
            return
        self._call("POST", "/api/freelance/clients",
                   {"niche": niche, "service": service},
                   self.clients.result, self.clients.button)

    def _price_service(self) -> None:
        service = self.price.value("service")
        if not service:
            return
        self._call("POST", "/api/freelance/price", {"service": service},
                   self.price.result, self.price.button)


# ── Tab 4: 自定义Agent管理 (Custom Agents) ──────────────────────────────────

class _AgentCard(QFrame):
    """A card displaying a single custom agent with action buttons."""

    execute_requested = Signal(str, str)   # agent_id, agent_name
    edit_requested = Signal(str)           # agent_id
    delete_requested = Signal(str)         # agent_id
    toggle_requested = Signal(str, bool)  # agent_id, is_active

    def __init__(self, agent_data: dict) -> None:
        super().__init__()
        self.agent_id = agent_data.get("agent_id", "")
        self.agent_data = agent_data
        self._build()

    def _build(self) -> None:
        self.setStyleSheet(
            f"_AgentCard {{ background-color: {COLORS['bg_secondary']};"
            f" border: 1px solid {COLORS['border']}; border-radius: 8px; }}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)

        d = self.agent_data
        name = d.get("name", "Unknown")
        desc = d.get("description", "")
        workers = d.get("assigned_workers", [])
        active = d.get("is_active", True)
        calls = d.get("call_count", 0)

        # Header
        header = QHBoxLayout()
        name_lbl = QLabel(f"🤖 {_esc(name)}")
        name_lbl.setStyleSheet(
            f"color: {COLORS['accent']}; font-weight: bold; font-size: 14px;"
        )
        header.addWidget(name_lbl)
        header.addStretch(1)

        status_text = "启用" if active else "禁用"
        status_color = COLORS.get("success", "#4caf50") if active else COLORS.get("text_secondary", "#888")
        status_lbl = QLabel(f"[{status_text}]")
        status_lbl.setStyleSheet(f"color: {status_color}; font-size: 12px;")
        header.addWidget(status_lbl)
        lay.addLayout(header)

        # Description
        if desc:
            desc_lbl = QLabel(_esc(desc))
            desc_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
            desc_lbl.setWordWrap(True)
            lay.addWidget(desc_lbl)

        # Workers
        if workers:
            workers_lbl = QLabel(f"工具: {_esc(', '.join(workers))}")
            workers_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
            lay.addWidget(workers_lbl)

        # Stats
        stats_lbl = QLabel(f"调用次数: {calls}")
        stats_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
        lay.addWidget(stats_lbl)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.btn_execute = QPushButton("调用")
        self.btn_execute.setObjectName("primary")
        self.btn_execute.clicked.connect(
            lambda: self.execute_requested.emit(self.agent_id, self.agent_data.get("name", ""))
        )
        btn_row.addWidget(self.btn_execute)

        self.btn_edit = QPushButton("编辑")
        self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(self.agent_id))
        btn_row.addWidget(self.btn_edit)

        self.btn_toggle = QPushButton("禁用" if self.agent_data.get("is_active") else "启用")
        self.btn_toggle.clicked.connect(
            lambda: self.toggle_requested.emit(self.agent_id, not self.agent_data.get("is_active", True))
        )
        btn_row.addWidget(self.btn_toggle)

        self.btn_delete = QPushButton("删除")
        self.btn_delete.setStyleSheet(f"color: {COLORS.get('error', '#ef5350')};")
        self.btn_delete.clicked.connect(lambda: self.delete_requested.emit(self.agent_id))
        btn_row.addWidget(self.btn_delete)

        lay.addLayout(btn_row)

    def update_data(self, data: dict) -> None:
        self.agent_data = data
        # Rebuild would be complex; just refresh the toggle button text
        self.btn_toggle.setText("禁用" if data.get("is_active") else "启用")


class CustomAgentTab(_BaseTab):
    """Tab for creating, configuring, calling, and deleting custom sub-agents."""

    def __init__(self) -> None:
        super().__init__()
        self._agent_cards: dict[str, _AgentCard] = {}
        self._available_workers: list[dict] = []
        self._active_workers: list[_ApiWorker] = []  # keep refs alive
        self._build_ui()

    def _build_ui(self) -> None:
        self._add_header("🤖", "自定义智能体管理")

        # Action bar
        action_row = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新列表")
        self.btn_refresh.clicked.connect(self.load_agents)
        action_row.addWidget(self.btn_refresh)

        self.btn_create = QPushButton("+ 创建新Agent")
        self.btn_create.setObjectName("primary")
        self.btn_create.clicked.connect(self._show_create_dialog)
        action_row.addWidget(self.btn_create)

        action_row.addStretch(1)
        self.count_label = QLabel("共 0 个Agent")
        self.count_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        action_row.addWidget(self.count_label)

        container = QWidget()
        container.setLayout(action_row)
        self._add_widget(container)

        # Agent list container
        self.agents_container = QVBoxLayout()
        self.agents_container.setSpacing(8)
        self.agents_container.addStretch(1)
        agents_widget = QWidget()
        agents_widget.setLayout(self.agents_container)
        self._add_widget(agents_widget)

    def set_token(self, token: str) -> None:
        """Override to also load workers and agents when token is set."""
        super().set_token(token)
        if token:
            self._load_workers()
            self.load_agents()

    def _load_workers(self) -> None:
        """Load available workers from backend."""
        worker = _ApiWorker("GET", "/api/custom-agents/workers/list", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(self._on_workers_loaded)
        self._active_workers.append(worker)
        worker.finished.connect(lambda: self._active_workers.remove(worker) if worker in self._active_workers else None)
        worker.start()

    def _on_workers_loaded(self, data: dict) -> None:
        self._available_workers = data.get("workers", [])

    def load_agents(self) -> None:
        """Load custom agents from backend."""
        # Clear existing cards
        for card in self._agent_cards.values():
            card.deleteLater()
        self._agent_cards.clear()

        worker = _ApiWorker("GET", "/api/custom-agents", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(self._on_agents_loaded)
        worker.error_occurred.connect(self._on_load_error)
        self._active_workers.append(worker)
        worker.finished.connect(lambda: self._active_workers.remove(worker) if worker in self._active_workers else None)
        worker.start()

    def _on_agents_loaded(self, data: dict) -> None:
        agents = data.get("agents", [])
        self.count_label.setText(f"共 {len(agents)} 个Agent")

        for agent_data in agents:
            card = _AgentCard(agent_data)
            card.execute_requested.connect(self._execute_agent)
            card.edit_requested.connect(self._edit_agent)
            card.delete_requested.connect(self._delete_agent)
            card.toggle_requested.connect(self._toggle_agent)
            # Insert before the stretch
            self.agents_container.insertWidget(self.agents_container.count() - 1, card)
            self._agent_cards[agent_data["agent_id"]] = card

    def _on_load_error(self, msg: str) -> None:
        self.count_label.setText(f"加载失败: {msg[:30]}")

    def _show_create_dialog(self) -> None:
        """Show dialog for creating a new agent."""
        dialog = _AgentEditDialog(self._available_workers, parent=self)
        dialog.accepted.connect(self._on_create_submitted)
        dialog.exec()

    def _on_create_submitted(self, data: dict) -> None:
        """Handle create agent form submission."""
        worker = _ApiWorker("POST", "/api/custom-agents", data, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_agents())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _edit_agent(self, agent_id: str) -> None:
        """Show edit dialog for an agent."""
        # Fetch agent details first
        worker = _ApiWorker("GET", f"/api/custom-agents/{agent_id}", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda data: self._show_edit_dialog(agent_id, data))
        worker.start()

    def _show_edit_dialog(self, agent_id: str, agent_data: dict) -> None:
        dialog = _AgentEditDialog(self._available_workers, agent_data, parent=self)
        dialog.accepted.connect(lambda data: self._on_edit_submitted(agent_id, data))
        dialog.exec()

    def _on_edit_submitted(self, agent_id: str, data: dict) -> None:
        worker = _ApiWorker("PUT", f"/api/custom-agents/{agent_id}", data, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_agents())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _delete_agent(self, agent_id: str) -> None:
        """Delete a custom agent."""
        reply = QMessageBox.question(
            self, "确认删除", "确定要删除这个智能体吗？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        worker = _ApiWorker("DELETE", f"/api/custom-agents/{agent_id}", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_agents())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _toggle_agent(self, agent_id: str, is_active: bool) -> None:
        """Enable or disable a custom agent."""
        worker = _ApiWorker(
            "PUT", f"/api/custom-agents/{agent_id}",
            {"is_active": is_active}, self._token,
        )
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_agents())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _execute_agent(self, agent_id: str, agent_name: str) -> None:
        """Show execution dialog and call the agent."""
        dialog = _AgentExecuteDialog(agent_id, agent_name, self._token, parent=self)
        dialog.exec()

    def _on_error(self, msg: str) -> None:
        QMessageBox.warning(self, "操作失败", msg)


class _AgentEditDialog(QDialog):  # type: ignore[name-defined]
    """Dialog for creating or editing a custom agent."""

    accepted_data = Signal(dict)

    def __init__(
        self,
        available_workers: list[dict],
        agent_data: dict | None = None,
        parent: QWidget | None = None,
    ) -> None:
        # Lazy import QDialog
        from PySide6.QtWidgets import QDialog
        super().__init__(parent) if parent else QDialog.__init__(self)  # type: ignore[misc]
        self._available_workers = available_workers
        self._is_edit = agent_data is not None
        self.setWindowTitle("编辑Agent" if self._is_edit else "创建新Agent")
        self.setMinimumWidth(500)
        self._build_ui(agent_data or {})

    def _build_ui(self, data: dict) -> None:
        from PySide6.QtWidgets import QDialog

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Name
        self.name_input = QLineEdit(data.get("name", ""))
        self.name_input.setPlaceholderText("Agent名称，如：翻译助手")
        layout.addWidget(QLabel("名称:"))
        layout.addWidget(self.name_input)

        # Description
        self.desc_input = QLineEdit(data.get("description", ""))
        self.desc_input.setPlaceholderText("简短描述，如：专门处理多语言翻译")
        layout.addWidget(QLabel("描述:"))
        layout.addWidget(self.desc_input)

        # System prompt
        self.prompt_edit = QTextEdit(data.get("system_prompt", ""))
        self.prompt_edit.setPlaceholderText(
            "系统提示词（可选）。\n留空将使用默认提示词。\n定义Agent的角色、能力和行为规范。"
        )
        self.prompt_edit.setMinimumHeight(100)
        layout.addWidget(QLabel("系统提示词:"))
        layout.addWidget(self.prompt_edit)

        # Assigned workers
        layout.addWidget(QLabel("分配工具:"))
        workers_group = QGroupBox()
        workers_layout = QGridLayout(workers_group)
        self.worker_checks: list[QCheckBox] = []
        assigned = set(data.get("assigned_workers", ["web"]))
        for i, w in enumerate(self._available_workers):
            cb = QCheckBox(f"{w['name']} ({', '.join(w.get('capabilities', []))})")
            cb.setChecked(w["name"] in assigned)
            self.worker_checks.append(cb)
            workers_layout.addWidget(cb, i // 2, i % 2)
        layout.addWidget(workers_group)

        # Model
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("模型 (留空用默认):"))
        self.model_input = QLineEdit(data.get("model", ""))
        self.model_input.setPlaceholderText("如 deepseek-chat")
        model_row.addWidget(self.model_input)

        model_row.addWidget(QLabel("温度:"))
        temp_val = int(float(data.get("temperature", 0.3)) * 10)
        self.temp_slider = QSlider(Qt.Orientation.Horizontal)
        self.temp_slider.setRange(0, 20)
        self.temp_slider.setValue(temp_val)
        self.temp_label = QLabel(f"{temp_val / 10:.1f}")
        self.temp_slider.valueChanged.connect(lambda v: self.temp_label.setText(f"{v / 10:.1f}"))
        model_row.addWidget(self.temp_slider)
        model_row.addWidget(self.temp_label)
        layout.addLayout(model_row)

        # Buttons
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
            QMessageBox.warning(self, "提示", "请输入Agent名称")
            return

        assigned = [
            self._available_workers[i]["name"]
            for i, cb in enumerate(self.worker_checks)
            if cb.isChecked()
        ]
        if not assigned:
            assigned = ["web"]  # Default

        data = {
            "name": name,
            "description": self.desc_input.text().strip(),
            "system_prompt": self.prompt_edit.toPlainText().strip(),
            "assigned_workers": assigned,
            "model": self.model_input.text().strip(),
            "temperature": self.temp_slider.value() / 10,
        }
        self.accepted_data.emit(data)
        self.accept()


class _AgentExecuteDialog(QDialog):  # type: ignore[name-defined]
    """Dialog for executing a custom agent with user input."""

    def __init__(self, agent_id: str, agent_name: str, token: str, parent: QWidget | None = None) -> None:
        from PySide6.QtWidgets import QDialog
        QDialog.__init__(self, parent)
        self._agent_id = agent_id
        self._token = token
        self.setWindowTitle(f"调用: {agent_name}")
        self.setMinimumSize(500, 400)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        layout.addWidget(QLabel("输入任务描述:"))
        self.input_edit = QTextEdit()
        self.input_edit.setPlaceholderText("描述你希望这个Agent完成的任务…")
        self.input_edit.setMinimumHeight(80)
        layout.addWidget(self.input_edit)

        self.btn_run = QPushButton("执行")
        self.btn_run.setObjectName("primary")
        self.btn_run.clicked.connect(self._execute)
        layout.addWidget(self.btn_run)

        layout.addWidget(QLabel("结果:"))
        self.result_box = ResultBox()
        self.result_box.setMinimumHeight(150)
        layout.addWidget(self.result_box)

    def _execute(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            return

        self.btn_run.setEnabled(False)
        self.result_box.show_loading()

        worker = _ApiWorker(
            "POST", f"/api/custom-agents/{self._agent_id}/execute",
            {"input": text}, self._token,
        )
        worker.token_acquired.connect(lambda t: setattr(self, "_token", t))
        worker.result_ready.connect(self._on_result)
        worker.error_occurred.connect(self.result_box.show_error)
        worker.result_ready.connect(lambda _: self.btn_run.setEnabled(True))
        worker.error_occurred.connect(lambda _: self.btn_run.setEnabled(True))
        worker.start()

    def _on_result(self, data: dict) -> None:
        if "response" in data:
            self.result_box.setPlainText(str(data["response"]))
        else:
            self.result_box.show_result(data)


# ── Tab 5: Skill管理 (Skill Manager) ────────────────────────────────────────

class _SkillCard(QFrame):
    """A card displaying a single skill with management buttons."""

    view_requested = Signal(str)    # skill name
    edit_requested = Signal(str)    # skill name
    delete_requested = Signal(str)  # skill name
    toggle_requested = Signal(str, bool)  # name, enable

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

        # Header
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

        # Description
        if desc:
            desc_lbl = QLabel(_esc(desc))
            desc_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px;")
            desc_lbl.setWordWrap(True)
            lay.addWidget(desc_lbl)

        # Author
        if author:
            author_lbl = QLabel(f"作者: {_esc(author)}")
            author_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 11px;")
            lay.addWidget(author_lbl)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.btn_view = QPushButton("查看")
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

        # Enable/Disable toggle (works for both builtin and custom)
        self.btn_toggle = QPushButton("禁用" if active else "启用")
        self.btn_toggle.clicked.connect(
            lambda: self.toggle_requested.emit(self.skill_name, not active)
        )
        btn_row.addWidget(self.btn_toggle)

        lay.addLayout(btn_row)


class SkillManagerTab(_BaseTab):
    """Tab for managing skills: create, view, edit, delete, enable/disable."""

    def __init__(self) -> None:
        super().__init__()
        self._skill_cards: dict[str, _SkillCard] = {}
        self._active_workers: list[_ApiWorker] = []  # keep refs alive
        self._build_ui()

    def _build_ui(self) -> None:
        self._add_header("📦", "Skill 技能管理")

        # Action bar
        action_row = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新列表")
        self.btn_refresh.clicked.connect(self.load_skills)
        action_row.addWidget(self.btn_refresh)

        self.btn_create = QPushButton("+ 创建新Skill")
        self.btn_create.setObjectName("primary")
        self.btn_create.clicked.connect(self._show_create_dialog)
        action_row.addWidget(self.btn_create)

        action_row.addStretch(1)
        self.count_label = QLabel("共 0 个Skill")
        self.count_label.setStyleSheet(f"color: {COLORS['text_secondary']};")
        action_row.addWidget(self.count_label)

        container = QWidget()
        container.setLayout(action_row)
        self._add_widget(container)

        # Skill list container
        self.skills_container = QVBoxLayout()
        self.skills_container.setSpacing(8)
        self.skills_container.addStretch(1)
        skills_widget = QWidget()
        skills_widget.setLayout(self.skills_container)
        self._add_widget(skills_widget)

    def set_token(self, token: str) -> None:
        """Override to also load skills when token is set."""
        super().set_token(token)
        if token:
            self.load_skills()

    def load_skills(self) -> None:
        """Load skills from backend."""
        for card in self._skill_cards.values():
            card.deleteLater()
        self._skill_cards.clear()

        worker = _ApiWorker("GET", "/api/skills/manage/list", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(self._on_skills_loaded)
        worker.error_occurred.connect(self._on_load_error)
        self._active_workers.append(worker)
        worker.finished.connect(lambda: self._active_workers.remove(worker) if worker in self._active_workers else None)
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
            self.skills_container.insertWidget(self.skills_container.count() - 1, card)
            self._skill_cards[skill_data["name"]] = card

    def _on_load_error(self, msg: str) -> None:
        self.count_label.setText(f"加载失败: {msg[:30]}")

    def _show_create_dialog(self) -> None:
        dialog = _SkillEditDialog(parent=self)
        dialog.accepted_data.connect(self._on_create_submitted)
        dialog.exec()

    def _on_create_submitted(self, data: dict) -> None:
        worker = _ApiWorker("POST", "/api/skills/manage/create", data, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _view_skill(self, name: str) -> None:
        """View skill body content."""
        worker = _ApiWorker("GET", f"/api/skills/manage/{name}/body", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(
            lambda data: self._show_skill_body(name, data)
        )
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _show_skill_body(self, name: str, data: dict) -> None:
        from PySide6.QtWidgets import QDialog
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

    def _edit_skill(self, name: str) -> None:
        """Edit a skill — fetch body first, then show edit dialog."""
        worker = _ApiWorker("GET", f"/api/skills/manage/{name}/body", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(
            lambda data: self._show_edit_dialog(name, data)
        )
        worker.start()

    def _show_edit_dialog(self, name: str, body_data: dict) -> None:
        dialog = _SkillEditDialog(body_data, parent=self)
        dialog.accepted_data.connect(lambda data: self._on_edit_submitted(name, data))
        dialog.exec()

    def _on_edit_submitted(self, name: str, data: dict) -> None:
        worker = _ApiWorker("PUT", f"/api/skills/manage/{name}", data, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _delete_skill(self, name: str) -> None:
        reply = QMessageBox.question(
            self, "确认删除", f"确定要删除Skill '{name}'吗？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        worker = _ApiWorker("DELETE", f"/api/skills/manage/{name}", None, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _toggle_skill(self, name: str, enable: bool) -> None:
        """Enable or disable a skill using the existing toggle endpoint."""
        worker = _ApiWorker("POST", f"/api/skills/{name}/toggle", {"enable": enable}, self._token)
        worker.token_acquired.connect(self.set_token)
        worker.result_ready.connect(lambda _: self.load_skills())
        worker.error_occurred.connect(self._on_error)
        worker.start()

    def _on_error(self, msg: str) -> None:
        QMessageBox.warning(self, "操作失败", msg)


class _SkillEditDialog(QDialog):  # type: ignore[name-defined]
    """Dialog for creating or editing a skill."""

    accepted_data = Signal(dict)

    def __init__(self, skill_data: dict | None = None, parent: QWidget | None = None) -> None:
        from PySide6.QtWidgets import QDialog
        QDialog.__init__(self, parent)
        self._is_edit = skill_data is not None
        self.setWindowTitle("编辑Skill" if self._is_edit else "创建新Skill")
        self.setMinimumWidth(550)
        self._build_ui(skill_data or {})

    def _build_ui(self, data: dict) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Name
        self.name_input = QLineEdit(data.get("name", ""))
        self.name_input.setPlaceholderText("Skill名称，如：api-doc-generator")
        if self._is_edit:
            self.name_input.setReadOnly(True)
        layout.addWidget(QLabel("名称:"))
        layout.addWidget(self.name_input)

        # Description
        self.desc_input = QLineEdit(data.get("description", ""))
        self.desc_input.setPlaceholderText("简短描述")
        layout.addWidget(QLabel("描述:"))
        layout.addWidget(self.desc_input)

        # Body (markdown)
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

        # Version
        ver_row = QHBoxLayout()
        ver_row.addWidget(QLabel("版本:"))
        self.ver_input = QLineEdit(data.get("version", "1.0.0"))
        ver_row.addWidget(self.ver_input)
        ver_row.addStretch(1)
        layout.addLayout(ver_row)

        # Buttons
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


# ── Top-level page ─────────────────────────────────────────────────────────

class AgentsPage(QWidget):
    """Container widget with sub-agent tool tabs and custom agent management."""

    def __init__(self) -> None:
        super().__init__()
        self._build()

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.tabs = QTabWidget()
        self.finance_tab = FinanceTab()
        self.content_tab = ContentTab()
        self.freelance_tab = FreelanceTab()
        self.custom_agent_tab = CustomAgentTab()
        self.tabs.addTab(self.finance_tab, "💰 金融行情")
        self.tabs.addTab(self.content_tab, "✍️ 内容创作")
        self.tabs.addTab(self.freelance_tab, "💼 自由职业")
        self.tabs.addTab(self.custom_agent_tab, "🤖 自定义Agent")
        lay.addWidget(self.tabs)

    def set_token(self, token: str) -> None:
        """Propagate the auth token to all sub-tabs."""
        self.finance_tab.set_token(token)
        self.content_tab.set_token(token)
        self.freelance_tab.set_token(token)
        self.custom_agent_tab.set_token(token)

    # Map navigation names (emitted by DashboardPage) to tab indices.
    _TAB_INDEX = {
        "market": 0,
        "finance": 0,
        "content": 1,
        "outsourcing": 2,
        "freelance": 2,
        "custom": 3,
    }

    def switch_to(self, name: str) -> None:
        """Switch to the tab matching a navigation name."""
        index = self._TAB_INDEX.get(name)
        if index is not None:
            self.tabs.setCurrentIndex(index)
