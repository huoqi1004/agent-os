"""Finance Worker: real-time market data, price alerts, and trading signals.

Provides financial market capabilities for the Agent OS platform:
- Stock quotes (A-shares, US stocks, HK stocks)
- Cryptocurrency prices and market data
- Forex exchange rates
- Price alerts and monitoring
- Trading signal generation (technical analysis)

All data fetched from free public APIs — no API key required.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote_plus

from agentos.core.models import TaskItem, StepResult
from agentos.workers.base import BaseWorker

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://finance.eastmoney.com/",
}

# Price alert state: {symbol: {"price": float, "alert_above": float, "alert_below": float}}
_alerts: dict[str, dict] = {}


class FinanceWorker(BaseWorker):
    """Financial market data worker.

    Actions:
    - stock_quote: Get real-time stock price (A-shares, US, HK)
    - crypto_quote: Get cryptocurrency price (Bitcoin, Ethereum, etc.)
    - forex_quote: Get forex exchange rate
    - market_overview: Get market overview (indices, top gainers/losers)
    - set_alert: Set price alert for a symbol
    - check_alerts: Check all active price alerts
    - trading_signal: Generate simple technical analysis signals
    - stock_search: Search for stock codes by name
    """

    name = "finance"
    capabilities = [
        "stock_quote", "crypto_quote", "forex_quote", "market_overview",
        "set_alert", "check_alerts", "trading_signal", "stock_search",
    ]

    def __init__(self) -> None:
        self._session = None

    async def _get_session(self):
        if self._session is None:
            import aiohttp
            self._session = aiohttp.ClientSession(
                headers=_HEADERS,
                timeout=aiohttp.ClientTimeout(total=10),
            )
        return self._session

    async def execute(self, task: TaskItem, automator: object,
                      input_engine: object) -> StepResult:
        action = task.action
        params = task.params or {}

        try:
            if action == "stock_quote":
                return await self._stock_quote(task, params)
            elif action == "crypto_quote":
                return await self._crypto_quote(task, params)
            elif action == "forex_quote":
                return await self._forex_quote(task, params)
            elif action == "market_overview":
                return await self._market_overview(task, params)
            elif action == "set_alert":
                return self._set_alert(task, params)
            elif action == "check_alerts":
                return await self._check_alerts(task, params)
            elif action == "trading_signal":
                return await self._trading_signal(task, params)
            elif action == "stock_search":
                return await self._stock_search(task, params)
            else:
                return StepResult(
                    task_id=task.task_id, success=False,
                    error=f"Unknown finance action: {action}",
                )
        except Exception as e:
            logger.exception("FinanceWorker %s failed", action)
            return StepResult(
                task_id=task.task_id, success=False,
                description=task.description, error=str(e),
            )

    def is_sensitive(self, task: TaskItem) -> bool:
        """Finance operations are read-only, not sensitive."""
        return False

    # ── Stock Quote (EastMoney API) ──────────────────────────────

    async def _stock_quote(self, task: TaskItem, params: dict) -> StepResult:
        """Get real-time stock price.

        Supports A-shares (sh600519, sz000001), US stocks (AAPL),
        HK stocks (00700).
        """
        symbol = params.get("symbol", "").upper().strip()
        if not symbol:
            return StepResult(task_id=task.task_id, success=False,
                              error="No stock symbol provided")

        session = await self._get_session()

        # Determine market and format symbol for EastMoney push2 API
        em_symbol = self._format_em_symbol(symbol)
        url = f"https://push2.eastmoney.com/api/qt/stock/get?secid={em_symbol}&fields=f43,f44,f45,f46,f47,f48,f50,f51,f52,f55,f57,f58,f60,f116,f117,f162,f170,f171,f292"

        try:
            async with session.get(url) as resp:
                data = await resp.json(content_type=None)

            if not data or not data.get("data"):
                # Fallback: try Sina API
                return await self._stock_quote_sina(task, params, symbol)

            d = data["data"]
            price = d.get("f43", 0) / 100 if d.get("f43") else 0
            change = d.get("f170", 0) / 100 if d.get("f170") else 0
            change_pct = d.get("f171", 0) / 100 if d.get("f171") else 0
            high = d.get("f44", 0) / 100 if d.get("f44") else 0
            low = d.get("f45", 0) / 100 if d.get("f45") else 0
            open_p = d.get("f46", 0) / 100 if d.get("f46") else 0
            volume = d.get("f47", 0)  # 手
            amount = d.get("f48", 0)  # 元
            prev_close = d.get("f60", 0) / 100 if d.get("f60") else 0
            market_cap = d.get("f116", 0)  # 元
            pe_ratio = d.get("f162", 0) / 100 if d.get("f162") else 0
            name = d.get("f58", symbol)

            # Format volume/amount
            vol_str = self._format_number(volume)
            amt_str = self._format_number(amount)
            cap_str = self._format_number(market_cap)

            arrow = "📈" if change >= 0 else "📉"
            text = (
                f"{name} ({symbol})\n"
                f"  当前价: ¥{price:.2f} {arrow} {change:+.2f} ({change_pct:+.2f}%)\n"
                f"  今开: {open_p:.2f} | 昨收: {prev_close:.2f}\n"
                f"  最高: {high:.2f} | 最低: {low:.2f}\n"
                f"  成交量: {vol_str}手 | 成交额: {amt_str}\n"
                f"  总市值: {cap_str} | 市盈率: {pe_ratio:.2f}"
            )

            return StepResult(
                task_id=task.task_id, success=True,
                description=f"股票行情: {name} {price:.2f} {change_pct:+.2f}%",
                data={
                    "symbol": symbol, "name": name, "price": price,
                    "change": change, "change_pct": change_pct,
                    "high": high, "low": low, "open": open_p,
                    "prev_close": prev_close, "volume": volume,
                    "amount": amount, "market_cap": market_cap,
                    "pe_ratio": pe_ratio, "text": text,
                },
            )
        except Exception as e:
            logger.warning("EastMoney stock quote failed: %s, trying Sina", e)
            return await self._stock_quote_sina(task, params, symbol)

    async def _stock_quote_sina(self, task: TaskItem, params: dict,
                                symbol: str) -> StepResult:
        """Fallback: Sina Finance API."""
        session = await self._get_session()
        sina_code = self._format_sina_code(symbol)
        url = f"https://hq.sinajs.cn/list={sina_code}"

        try:
            async with session.get(url, headers={"Referer": "https://finance.sina.com.cn"}) as resp:
                text_raw = await resp.text(errors="ignore")

            # Parse Sina format: var hq_str_sh600519="贵州茅台,1800.00,..."
            match = re.search(r'"([^"]+)"', text_raw)
            if not match:
                return StepResult(task_id=task.task_id, success=False,
                                  error=f"Stock not found: {symbol}")

            fields = match.group(1).split(",")
            if len(fields) < 10:
                return StepResult(task_id=task.task_id, success=False,
                                  error=f"Invalid data for: {symbol}")

            name = fields[0]
            open_p = float(fields[1]) if fields[1] else 0
            prev_close = float(fields[2]) if fields[2] else 0
            price = float(fields[3]) if fields[3] else 0
            high = float(fields[4]) if fields[4] else 0
            low = float(fields[5]) if fields[5] else 0
            volume = float(fields[8]) if fields[8] else 0
            amount = float(fields[9]) if fields[9] else 0

            change = price - prev_close if prev_close else 0
            change_pct = (change / prev_close * 100) if prev_close else 0

            arrow = "📈" if change >= 0 else "📉"
            text = (
                f"{name} ({symbol})\n"
                f"  当前价: ¥{price:.2f} {arrow} {change:+.2f} ({change_pct:+.2f}%)\n"
                f"  今开: {open_p:.2f} | 昨收: {prev_close:.2f}\n"
                f"  最高: {high:.2f} | 最低: {low:.2f}\n"
                f"  成交量: {self._format_number(volume)} | 成交额: {self._format_number(amount)}"
            )

            return StepResult(
                task_id=task.task_id, success=True,
                description=f"股票行情: {name} {price:.2f} {change_pct:+.2f}%",
                data={
                    "symbol": symbol, "name": name, "price": price,
                    "change": change, "change_pct": change_pct,
                    "high": high, "low": low, "open": open_p,
                    "prev_close": prev_close, "volume": volume,
                    "amount": amount, "text": text,
                },
            )
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Stock quote failed: {e}")

    def _format_em_symbol(self, symbol: str) -> str:
        """Format stock symbol for EastMoney API secid.

        A-shares: sh600519 → 1.600519, sz000001 → 0.000001
        US stocks: AAPL → 105.AAPL
        HK stocks: 00700 → 116.00700
        """
        symbol = symbol.upper()
        if symbol.startswith("SH"):
            return f"1.{symbol[2:]}"
        elif symbol.startswith("SZ"):
            return f"0.{symbol[2:]}"
        elif symbol.startswith("BJ"):
            return f"0.{symbol[2:]}"  # Beijing exchange
        elif re.match(r"^\d{5}$", symbol):
            return f"116.{symbol}"  # HK 5-digit
        elif re.match(r"^[A-Z]+$", symbol):
            return f"105.{symbol}"  # US stock
        else:
            return f"1.{symbol}"  # Default: Shanghai

    def _format_sina_code(self, symbol: str) -> str:
        """Format stock symbol for Sina API."""
        symbol = symbol.upper()
        if symbol.startswith("SH") or symbol.startswith("SZ") or symbol.startswith("BJ"):
            return symbol.lower()
        elif re.match(r"^\d{5}$", symbol):
            return f"hk{symbol}"
        elif re.match(r"^[A-Z]+$", symbol):
            return f"gb_{symbol.lower()}"
        return symbol.lower()

    # ── Cryptocurrency Quote ─────────────────────────────────────

    async def _crypto_quote(self, task: TaskItem, params: dict) -> StepResult:
        """Get cryptocurrency price from CoinGecko (free API, no key)."""
        coin = params.get("symbol", "").lower().strip()
        currency = params.get("currency", "usd").lower()

        if not coin:
            return StepResult(task_id=task.task_id, success=False,
                              error="No crypto symbol provided (e.g. bitcoin, ethereum)")

        session = await self._get_session()
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={coin}&vs_currencies={currency}&include_24hr_change=true&include_market_cap=true&include_24hr_vol=true"

        try:
            async with session.get(url) as resp:
                data = await resp.json(content_type=None)

            if coin not in data:
                # Try search by symbol
                search_url = f"https://api.coingecko.com/api/v3/search?query={coin}"
                async with session.get(search_url) as sresp:
                    sdata = await sresp.json(content_type=None)
                coins = sdata.get("coins", [])
                if coins:
                    coin_id = coins[0]["id"]
                    url2 = f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies={currency}&include_24hr_change=true&include_market_cap=true&include_24hr_vol=true"
                    async with session.get(url2) as resp2:
                        data = await resp2.json(content_type=None)
                    coin = coin_id
                else:
                    return StepResult(task_id=task.task_id, success=False,
                                      error=f"Crypto not found: {coin}")

            d = data[coin]
            price = d.get(currency, 0)
            change_24h = d.get(f"{currency}_24h_change", 0)
            market_cap = d.get(f"{currency}_market_cap", 0)
            vol_24h = d.get(f"{currency}_24h_vol", 0)

            arrow = "📈" if change_24h >= 0 else "📉"
            text = (
                f"{coin.upper()}\n"
                f"  价格: ${price:,.2f} {arrow} ({change_24h:+.2f}% 24h)\n"
                f"  24h成交额: ${self._format_number(vol_24h)}\n"
                f"  市值: ${self._format_number(market_cap)}"
            )

            return StepResult(
                task_id=task.task_id, success=True,
                description=f"加密货币: {coin.upper()} ${price:,.2f} ({change_24h:+.2f}%)",
                data={
                    "symbol": coin, "price": price, "currency": currency,
                    "change_24h": change_24h, "market_cap": market_cap,
                    "volume_24h": vol_24h, "text": text,
                },
            )
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Crypto quote failed: {e}")

    # ── Forex Quote ──────────────────────────────────────────────

    async def _forex_quote(self, task: TaskItem, params: dict) -> StepResult:
        """Get forex exchange rate."""
        base = params.get("base", "USD").upper()
        target = params.get("target", "CNY").upper()

        session = await self._get_session()
        # Use exchangerate-api free endpoint
        url = f"https://open.er-api.com/v6/latest/{base}"

        try:
            async with session.get(url) as resp:
                data = await resp.json(content_type=None)

            rates = data.get("rates", {})
            rate = rates.get(target)

            if rate is None:
                return StepResult(task_id=task.task_id, success=False,
                                  error=f"Rate not found: {base}/{target}")

            text = f"汇率: 1 {base} = {rate:.4f} {target} (更新: {data.get('time_last_update_utc', 'N/A')})"

            return StepResult(
                task_id=task.task_id, success=True,
                description=f"汇率: {base}/{target} = {rate:.4f}",
                data={
                    "base": base, "target": target, "rate": rate,
                    "update_time": data.get("time_last_update_utc", ""),
                    "text": text,
                },
            )
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Forex quote failed: {e}")

    # ── Market Overview ──────────────────────────────────────────

    async def _market_overview(self, task: TaskItem, params: dict) -> StepResult:
        """Get market overview: major indices, top gainers/losers."""
        session = await self._get_session()

        # Get major indices via EastMoney
        indices = {
            "上证指数": "1.000001",
            "深证成指": "0.399001",
            "创业板指": "0.399006",
            "恒生指数": "100.HSI",
            "道琼斯": "100.DJIA",
            "纳斯达克": "100.NDX",
            "标普500": "100.SPX",
        }

        secids = ",".join(indices.values())
        url = f"https://push2.eastmoney.com/api/qt/ulist.np/get?fields=f1,f2,f3,f4,f6,f12,f14&secids={secids}"

        results = []
        try:
            async with session.get(url) as resp:
                data = await resp.json(content_type=None)

            if data and data.get("data") and data["data"].get("diff"):
                for item in data["data"]["diff"]:
                    name = item.get("f14", "")
                    price = item.get("f2", 0) / 100
                    change_pct = item.get("f3", 0) / 100
                    arrow = "📈" if change_pct >= 0 else "📉"
                    results.append({
                        "name": name, "price": price,
                        "change_pct": change_pct, "arrow": arrow,
                    })

            # Get top gainers/losers for A-shares
            gainers_url = "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=5&po=1&np=1&fltt=2&invt=2&fid=f3&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23&fields=f12,f14,f2,f3"
            async with session.get(gainers_url) as resp:
                gdata = await resp.json(content_type=None)

            gainers = []
            if gdata and gdata.get("data") and gdata["data"].get("diff"):
                for item in gdata["data"]["diff"][:5]:
                    gainers.append({
                        "code": item.get("f12", ""),
                        "name": item.get("f14", ""),
                        "price": item.get("f2", 0) / 100,
                        "change_pct": item.get("f3", 0) / 100,
                    })

            losers_url = "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=5&po=0&np=1&fltt=2&invt=2&fid=f3&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23&fields=f12,f14,f2,f3"
            async with session.get(losers_url) as resp:
                ldata = await resp.json(content_type=None)

            losers = []
            if ldata and ldata.get("data") and ldata["data"].get("diff"):
                for item in ldata["data"]["diff"][:5]:
                    losers.append({
                        "code": item.get("f12", ""),
                        "name": item.get("f14", ""),
                        "price": item.get("f2", 0) / 100,
                        "change_pct": item.get("f3", 0) / 100,
                    })

            # Format text
            lines = ["📊 市场概览", ""]
            lines.append("主要指数:")
            for r in results:
                lines.append(f"  {r['arrow']} {r['name']}: {r['price']:.2f} ({r['change_pct']:+.2f}%)")

            if gainers:
                lines.append("\n涨幅榜 Top 5:")
                for g in gainers:
                    lines.append(f"  🔥 {g['name']}({g['code']}): ¥{g['price']:.2f} (+{g['change_pct']:.2f}%)")

            if losers:
                lines.append("\n跌幅榜 Top 5:")
                for l in losers:
                    lines.append(f"  💧 {l['name']}({l['code']}): ¥{l['price']:.2f} ({l['change_pct']:.2f}%)")

            text = "\n".join(lines)

            return StepResult(
                task_id=task.task_id, success=True,
                description="市场概览",
                data={
                    "indices": results, "gainers": gainers,
                    "losers": losers, "text": text,
                },
            )
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Market overview failed: {e}")

    # ── Price Alerts ──────────────────────────────────────────────

    def _set_alert(self, task: TaskItem, params: dict) -> StepResult:
        """Set a price alert for a symbol."""
        symbol = params.get("symbol", "").upper()
        alert_above = params.get("alert_above")
        alert_below = params.get("alert_below")

        if not symbol:
            return StepResult(task_id=task.task_id, success=False,
                              error="No symbol provided")

        if alert_above is None and alert_below is None:
            return StepResult(task_id=task.task_id, success=False,
                              error="Provide alert_above or alert_below price")

        _alerts[symbol] = {
            "alert_above": alert_above,
            "alert_below": alert_below,
            "last_price": None,
        }

        conditions = []
        if alert_above is not None:
            conditions.append(f"高于 {alert_above}")
        if alert_below is not None:
            conditions.append(f"低于 {alert_below}")

        text = f"已设置 {symbol} 价格预警: {' 或 '.join(conditions)}"

        return StepResult(
            task_id=task.task_id, success=True,
            description=text, data={"symbol": symbol, **_alerts[symbol]},
        )

    async def _check_alerts(self, task: TaskItem, params: dict) -> StepResult:
        """Check all active price alerts."""
        if not _alerts:
            return StepResult(
                task_id=task.task_id, success=True,
                description="无活跃价格预警",
                data={"alerts": [], "text": "当前无活跃的价格预警。"},
            )

        triggered = []
        active = []

        for symbol, alert in _alerts.items():
            # Fetch current price
            try:
                # Try as stock first
                quote_task = TaskItem(
                    task_id=0, worker="finance", action="stock_quote",
                    params={"symbol": symbol}, description="Alert check",
                )
                result = await self._stock_quote(quote_task, {"symbol": symbol})

                if not result.success:
                    # Try as crypto
                    crypto_task = TaskItem(
                        task_id=0, worker="finance", action="crypto_quote",
                        params={"symbol": symbol.lower()}, description="Alert check",
                    )
                    result = await self._crypto_quote(crypto_task, {"symbol": symbol.lower()})

                if result.success and result.data:
                    current_price = result.data.get("price", 0)
                    alert["last_price"] = current_price

                    is_triggered = False
                    if alert.get("alert_above") and current_price >= alert["alert_above"]:
                        is_triggered = True
                        triggered.append({
                            "symbol": symbol, "price": current_price,
                            "condition": f">= {alert['alert_above']}",
                        })
                    if alert.get("alert_below") and current_price <= alert["alert_below"]:
                        is_triggered = True
                        triggered.append({
                            "symbol": symbol, "price": current_price,
                            "condition": f"<= {alert['alert_below']}",
                        })

                    if not is_triggered:
                        active.append({
                            "symbol": symbol, "price": current_price,
                            "alert_above": alert.get("alert_above"),
                            "alert_below": alert.get("alert_below"),
                        })
            except Exception as e:
                logger.warning("Alert check failed for %s: %s", symbol, e)

        lines = []
        if triggered:
            lines.append("🚨 触发的预警:")
            for t in triggered:
                lines.append(f"  {t['symbol']}: ¥{t['price']:.2f} ({t['condition']})")
        if active:
            lines.append("⏳ 监控中:")
            for a in active:
                lines.append(f"  {a['symbol']}: ¥{a['price']:.2f} (预警: {a.get('alert_above', '-')} / {a.get('alert_below', '-')})")

        return StepResult(
            task_id=task.task_id, success=True,
            description=f"预警检查: {len(triggered)} 触发, {len(active)} 监控中",
            data={
                "triggered": triggered, "active": active,
                "text": "\n".join(lines) if lines else "无预警",
            },
        )

    # ── Trading Signal ────────────────────────────────────────────

    async def _trading_signal(self, task: TaskItem, params: dict) -> StepResult:
        """Generate simple technical analysis trading signals.

        Fetches recent K-line data and computes:
        - MA5, MA10, MA20 (moving averages)
        - RSI (Relative Strength Index)
        - Simple buy/sell signal based on MA crossover + RSI
        """
        symbol = params.get("symbol", "").upper()
        period = params.get("period", "daily")  # daily, weekly

        if not symbol:
            return StepResult(task_id=task.task_id, success=False,
                              error="No symbol provided")

        session = await self._get_session()
        em_symbol = self._format_em_symbol(symbol)

        # Fetch K-line data (last 30 days)
        klt = "101" if period == "daily" else "102"  # 101=daily, 102=weekly
        url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={em_symbol}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57&klt={klt}&fqt=1&end=20500101&lmt=30"

        try:
            async with session.get(url) as resp:
                data = await resp.json(content_type=None)

            if not data or not data.get("data") or not data["data"].get("klines"):
                return StepResult(task_id=task.task_id, success=False,
                                  error=f"No K-line data for: {symbol}")

            klines = data["data"]["klines"]
            # Parse: "2024-01-01,open,close,high,low,volume,amount"
            closes = []
            for k in klines:
                parts = k.split(",")
                if len(parts) >= 3:
                    closes.append(float(parts[2]))

            if len(closes) < 20:
                return StepResult(task_id=task.task_id, success=False,
                                  error="Not enough data for analysis")

            # Calculate moving averages
            ma5 = sum(closes[-5:]) / 5
            ma10 = sum(closes[-10:]) / 10
            ma20 = sum(closes[-20:]) / 20
            current_price = closes[-1]

            # Calculate RSI (14 periods)
            if len(closes) >= 15:
                gains = []
                losses = []
                for i in range(1, min(15, len(closes))):
                    diff = closes[i] - closes[i-1]
                    if diff > 0:
                        gains.append(diff)
                        losses.append(0)
                    else:
                        gains.append(0)
                        losses.append(abs(diff))
                avg_gain = sum(gains) / len(gains) if gains else 0
                avg_loss = sum(losses) / len(losses) if losses else 0.001
                rs = avg_gain / avg_loss if avg_loss else 100
                rsi = 100 - (100 / (1 + rs))
            else:
                rsi = 50

            # Generate signal
            signals = []
            # MA crossover signal
            if ma5 > ma10 and ma10 > ma20:
                signals.append("MA多头排列 (上涨趋势)")
            elif ma5 < ma10 and ma10 < ma20:
                signals.append("MA空头排列 (下跌趋势)")
            elif ma5 > ma10:
                signals.append("MA5上穿MA10 (短期看涨)")
            else:
                signals.append("MA5下穿MA10 (短期看跌)")

            # RSI signal
            if rsi > 70:
                signals.append(f"RSI={rsi:.1f} 超买区域 (注意回调风险)")
            elif rsi < 30:
                signals.append(f"RSI={rsi:.1f} 超卖区域 (可能反弹)")
            else:
                signals.append(f"RSI={rsi:.1f} 中性区间")

            # Overall recommendation
            buy_score = 0
            if ma5 > ma10: buy_score += 1
            if ma10 > ma20: buy_score += 1
            if rsi < 30: buy_score += 2
            elif rsi < 50: buy_score += 1
            if rsi > 70: buy_score -= 2

            if buy_score >= 3:
                recommendation = "🟢 偏多 (可考虑买入)"
            elif buy_score >= 1:
                recommendation = "🟡 中性偏多 (观望)"
            elif buy_score <= -2:
                recommendation = "🔴 偏空 (注意风险)"
            else:
                recommendation = "🟡 中性 (观望)"

            text = (
                f"📊 {symbol} 技术分析\n"
                f"  当前价: ¥{current_price:.2f}\n"
                f"  MA5: {ma5:.2f} | MA10: {ma10:.2f} | MA20: {ma20:.2f}\n"
                f"  RSI(14): {rsi:.1f}\n\n"
                f"  信号:\n" + "\n".join(f"    • {s}" for s in signals) +
                f"\n\n  综合建议: {recommendation}\n"
                f"  ⚠️ 仅供参考，不构成投资建议"
            )

            return StepResult(
                task_id=task.task_id, success=True,
                description=f"交易信号: {symbol} {recommendation}",
                data={
                    "symbol": symbol, "price": current_price,
                    "ma5": ma5, "ma10": ma10, "ma20": ma20,
                    "rsi": rsi, "signals": signals,
                    "recommendation": recommendation, "text": text,
                },
            )
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Trading signal failed: {e}")

    # ── Stock Search ─────────────────────────────────────────────

    async def _stock_search(self, task: TaskItem, params: dict) -> StepResult:
        """Search for stock codes by name."""
        keyword = params.get("query", "").strip()
        if not keyword:
            return StepResult(task_id=task.task_id, success=False,
                              error="No search query")

        session = await self._get_session()
        url = f"https://searchapi.eastmoney.com/api/suggest/get?input={quote_plus(keyword)}&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=10"

        try:
            async with session.get(url) as resp:
                data = await resp.json(content_type=None)

            results = []
            if data and data.get("QuotationCodeTable"):
                qct = data["QuotationCodeTable"]
                stocks = qct.get("Data", []) or []

                for s in stocks[:10]:
                    code = s.get("Code", "")
                    name = s.get("Name", "")
                    market = s.get("MktNum", "")

                    # Determine prefix
                    if market == "0":  # Shenzhen
                        full_code = f"SZ{code}"
                    elif market == "1":  # Shanghai
                        full_code = f"SH{code}"
                    elif market == "116":  # HK
                        full_code = code
                    else:
                        full_code = code

                    results.append({
                        "code": full_code, "name": name,
                        "market": market,
                    })

            text = f"股票搜索: {keyword}\n" + "\n".join(
                f"  {r['name']} ({r['code']})" for r in results
            ) if results else "未找到匹配的股票"

            return StepResult(
                task_id=task.task_id, success=bool(results),
                description=f"股票搜索: {len(results)} 条结果",
                data={"results": results, "text": text, "count": len(results)},
            )
        except Exception as e:
            return StepResult(task_id=task.task_id, success=False,
                              error=f"Stock search failed: {e}")

    # ── Utilities ──────────────────────────────────────────────────

    def _format_number(self, n: float) -> str:
        """Format large numbers with Chinese units."""
        if n is None or n == 0:
            return "0"
        abs_n = abs(n)
        if abs_n >= 1e12:
            return f"{n/1e12:.2f}万亿"
        elif abs_n >= 1e8:
            return f"{n/1e8:.2f}亿"
        elif abs_n >= 1e4:
            return f"{n/1e4:.2f}万"
        else:
            return f"{n:.0f}"

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
