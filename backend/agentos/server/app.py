"""FastAPI server with REST + WebSocket."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, Depends, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel

from agentos.config import CONFIG
from pathlib import Path as _Path
from agentos.core.models import WSMessage
from agentos.runtime import AgentOSRuntime

logger = logging.getLogger(__name__)

# Runtime singleton
_runtime: AgentOSRuntime | None = None

# Local auth token (generated per session, prevents cross-origin attacks)
_LOCAL_TOKEN: str = secrets.token_hex(16)


def get_runtime() -> AgentOSRuntime:
    global _runtime
    if _runtime is None:
        _runtime = AgentOSRuntime()
    return _runtime


def verify_token(token: str = Query(default="")) -> bool:
    """Verify local auth token for REST endpoints."""
    if not token or token != _LOCAL_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid or missing auth token")
    return True


# ── Server Bridge: push messages to WebSocket clients ─────────────────────

class ServerBridge:
    """Bridges runtime events to WebSocket clients."""

    def __init__(self) -> None:
        self._clients: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.append(ws)
        logger.info("WebSocket client connected. Total: %d", len(self._clients))

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self._clients:
            self._clients.remove(ws)
        logger.info("WebSocket client disconnected. Total: %d", len(self._clients))

    async def push(self, msg: WSMessage) -> None:
        """Push a message to all connected clients."""
        data = msg.to_dict()
        for ws in list(self._clients):
            try:
                await ws.send_json(data)
            except Exception:
                self._clients.remove(ws)


# ── Pydantic Models ────────────────────────────────────────────────────────

class CommandRequest(BaseModel):
    text: str
    source: str = "text"


class ConfigUpdate(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None


# ── FastAPI App ────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: init runtime on startup."""
    global _runtime
    logger.info("Starting Agent OS v2.0 server...")
    _runtime = get_runtime()
    _runtime.server_bridge = ServerBridge()
    # Enable tracer WebSocket notifications
    _runtime.enable_tracer_ws()
    # Connect to external MCP servers (async, non-blocking on failure)
    try:
        mcp_results = await _runtime.connect_mcp_servers()
        if mcp_results:
            logger.info("MCP servers connected: %s", mcp_results)
    except Exception as e:
        logger.warning("MCP server connection failed (non-fatal): %s", e)
    # Start web control screen updates if enabled
    if _runtime.web_bridge:
        await _runtime.web_bridge.start_screen_updates()
        logger.info("Web remote control started")
    logger.info("Agent OS v2.0 server started on %s:%d", CONFIG.server.host, CONFIG.server.port)
    yield
    # Cleanup: stop web control
    if _runtime and _runtime.web_bridge:
        await _runtime.web_bridge.stop_screen_updates()
    # Cleanup: disconnect MCP servers
    if _runtime and _runtime.mcp_client:
        await _runtime.mcp_client.disconnect_all()
    logger.info("Agent OS v2.0 server shutting down...")


app = FastAPI(title="Agent OS", version="2.0.0", lifespan=lifespan)

# Security: CORS restricted to localhost only (prevents cross-origin attacks)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8765",
        "http://localhost:8765",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ],
    allow_credentials=False,  # Security: no credentials with CORS
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)

# Security: TrustedHost — only allow localhost connections
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "0.0.0.0"],
)


# ── REST Endpoints ─────────────────────────────────────────────────────────

@app.get("/api/health")
async def health():
    """Health check — no auth required (public endpoint)."""
    return {"status": "ok", "platform": _runtime.platform if _runtime else "unknown"}


@app.get("/api/auth/token")
async def get_auth_token():
    """Return local auth token for trusted local clients.
    
    Security: This endpoint only works from localhost (enforced by TrustedHostMiddleware).
    The token must be included in all subsequent requests as ?token=xxx.
    """
    return {"token": _LOCAL_TOKEN}


@app.get("/api/config")
async def get_config(token: bool = Depends(verify_token)):
    return {
        "llm": {
            "provider": CONFIG.llm.provider,
            "base_url": CONFIG.llm.base_url,
            "model": CONFIG.llm.model,
            "has_api_key": bool(CONFIG.llm.api_key),
        },
        "voice": {
            "stt_model": CONFIG.voice.stt_model,
            "tts_voice": CONFIG.voice.tts_voice,
            "silent_mode": CONFIG.voice.silent_mode,
        },
        "automation": {
            "action_interval": CONFIG.automation.action_interval,
            "timeout": CONFIG.automation.timeout,
            "enable_confirmations": CONFIG.automation.enable_confirmations,
        },
        "server": {
            "host": CONFIG.server.host,
            "port": CONFIG.server.port,
        },
    }


@app.put("/api/config")
async def update_config(cfg: ConfigUpdate, token: bool = Depends(verify_token)):
    if cfg.api_key is not None:
        CONFIG.llm.api_key = cfg.api_key
    if cfg.base_url is not None:
        CONFIG.llm.base_url = cfg.base_url
    if cfg.model is not None:
        CONFIG.llm.model = cfg.model
    if cfg.temperature is not None:
        CONFIG.llm.temperature = cfg.temperature
    if cfg.max_tokens is not None:
        CONFIG.llm.max_tokens = cfg.max_tokens
    # Re-init LLM client
    if _runtime:
        _runtime.llm._init_client()
    return {"status": "updated"}


class LLMTestRequest(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None

@app.post("/api/llm/test")
async def test_llm_connection(req: LLMTestRequest, token: bool = Depends(verify_token)):
    """Test LLM connection by sending a minimal chat completion request.

    Uses the provided api_key/base_url/model if given (for pre-save testing),
    otherwise uses the current config.
    """
    import openai as _openai

    api_key = req.api_key or CONFIG.llm.api_key
    base_url = req.base_url or CONFIG.llm.base_url
    model = req.model or CONFIG.llm.model

    if not api_key:
        raise HTTPException(status_code=400, detail="未配置 API Key")

    try:
        client = _openai.OpenAI(api_key=api_key, base_url=base_url, timeout=10)
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "Hi"}],
            max_tokens=5,
            temperature=0,
        )
        reply = resp.choices[0].message.content or ""
        return {
            "success": True,
            "message": f"连接成功，模型回复: {reply[:50]}",
            "model": model,
            "base_url": base_url,
        }
    except _openai.AuthenticationError:
        raise HTTPException(status_code=401, detail="API Key 无效或已过期")
    except _openai.APIConnectionError as e:
        raise HTTPException(status_code=502, detail=f"无法连接到 {base_url}: {e}")
    except _openai.NotFoundError:
        raise HTTPException(status_code=404, detail=f"模型 {model} 不存在")
    except _openai.RateLimitError:
        raise HTTPException(status_code=429, detail="请求频率过高，请稍后重试")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"未知错误: {e}")


@app.get("/api/history")
async def get_history(limit: int = 20, token: bool = Depends(verify_token)):
    if not _runtime:
        return {"episodes": []}
    episodes = await _runtime.memory.episodic.get_recent(limit=limit)
    # Parse JSON fields for API response
    result = []
    for ep in episodes:
        item = dict(ep)
        for field in ("params", "result"):
            val = item.get(field, "")
            if isinstance(val, str) and val:
                try:
                    item[field] = json.loads(val)
                except (json.JSONDecodeError, TypeError):
                    pass
        result.append(item)
    return {"episodes": result}


@app.get("/api/conversation")
async def get_conversation(token: bool = Depends(verify_token)):
    """Get current conversation history (multi-turn context)."""
    if not _runtime:
        return {"messages": []}
    return {"messages": _runtime.get_conversation_history()}


@app.delete("/api/conversation")
async def clear_conversation(token: bool = Depends(verify_token)):
    """Clear conversation history (start a new conversation)."""
    if _runtime:
        _runtime.clear_conversation_history()
    return {"status": "ok"}


@app.get("/api/memory/stats")
async def memory_stats(token: bool = Depends(verify_token)):
    if not _runtime:
        return {"error": "runtime not initialized"}
    return _runtime.memory.get_stats()


@app.get("/api/skills")
async def list_skills(token: bool = Depends(verify_token)):
    if not _runtime:
        return {"skills": []}
    skills = _runtime.skill_registry.get_all()
    return {
        "skills": [
            {
                "name": s.name,
                "description": s.description,
                "version": s.version,
                "is_active": s.is_active,
                "author": s.author,
            }
            for s in skills
        ]
    }


@app.post("/api/skills/refresh")
async def refresh_skills(token: bool = Depends(verify_token)):
    if not _runtime:
        return {"error": "runtime not initialized"}
    skills = _runtime.skill_registry.refresh()
    return {"status": "refreshed", "count": len(skills)}


@app.post("/api/skills/{name}/toggle")
async def toggle_skill(name: str, active: bool = True, token: bool = Depends(verify_token)):
    if not _runtime:
        return {"error": "runtime not initialized"}
    if active:
        _runtime.skill_registry.enable(name)
    else:
        _runtime.skill_registry.disable(name)
    return {"status": "updated", "name": name, "is_active": active}


@app.delete("/api/memory")
async def clear_memory(token: bool = Depends(verify_token)):
    if not _runtime:
        return {"error": "runtime not initialized"}
    _runtime.memory.clear_all()
    return {"status": "cleared"}


@app.get("/api/stats")
async def get_stats(token: bool = Depends(verify_token)):
    if not _runtime:
        return {"error": "runtime not initialized"}
    return _runtime.get_stats()


# ── Phase 3: Observability / Tracing Endpoints ─────────────────────────────

@app.get("/api/traces")
async def get_traces(limit: int = 20, token: bool = Depends(verify_token)):
    """Get recent execution traces (summary view)."""
    if not _runtime:
        return {"traces": []}
    traces = _runtime.tracer.get_recent_traces(limit=limit)
    return {"traces": traces, "total": len(traces)}


@app.get("/api/traces/{trace_id}")
async def get_trace_detail(trace_id: str, token: bool = Depends(verify_token)):
    """Get detailed view of a specific trace with all spans and events."""
    if not _runtime:
        return {"error": "runtime not initialized"}
    trace = _runtime.tracer.get_trace(trace_id)
    if not trace:
        raise HTTPException(status_code=404, detail="Trace not found")
    return trace


@app.get("/api/tracer/stats")
async def tracer_stats(token: bool = Depends(verify_token)):
    """Get tracer statistics."""
    if not _runtime:
        return {"error": "runtime not initialized"}
    return _runtime.tracer.get_stats()


# ── Phase 3: Multi-Agent Status ────────────────────────────────────────────

@app.get("/api/agents/status")
async def agent_status(token: bool = Depends(verify_token)):
    """Get current status of all agents in the multi-agent system."""
    if not _runtime:
        return {"error": "runtime not initialized"}
    coord = _runtime.coordinator
    return {
        "planner": {
            "state": coord.planner.state.value,
            "plans_generated": coord.planner.plan_count,
        },
        "executor": coord.executor.stats | {"state": coord.executor.state.value},
        "reviewer": {
            "state": "active" if coord.reviewer else "disabled",
        },
        "messages": len(coord._message_bus),
        "retries": coord._retry_count,
    }


# ── Phase 3: MCP Endpoints ──────────────────────────────────────────────────

@app.get("/api/mcp/tools")
async def mcp_list_tools(token: bool = Depends(verify_token)):
    """List all available MCP tools (both external and Agent OS exposed)."""
    if not _runtime:
        return {"tools": [], "exposed_tools": []}

    # External tools (from connected MCP servers)
    external_tools = []
    if _runtime.mcp_client:
        tools = _runtime.mcp_client.get_available_tools()
        external_tools = [t.to_dict() for t in tools.tools]

    # Agent OS exposed tools
    exposed_tools = []
    if _runtime.mcp_server_adapter:
        exposed = _runtime.mcp_server_adapter.list_tools()
        exposed_tools = [t.to_dict() for t in exposed.tools]

    return {
        "external_tools": external_tools,
        "exposed_tools": exposed_tools,
        "mcp_enabled": CONFIG.mcp.mcp_enabled,
    }


@app.get("/api/mcp/status")
async def mcp_status(token: bool = Depends(verify_token)):
    """Get MCP server connection status."""
    if not _runtime or not _runtime.mcp_client:
        return {"enabled": False, "servers": []}
    return {
        "enabled": CONFIG.mcp.mcp_enabled,
        "servers": _runtime.mcp_client.get_status(),
        "total_tools": len(_runtime.mcp_client.registry.list_all()),
    }


@app.post("/api/mcp/call")
async def mcp_call_tool(body: dict, token: bool = Depends(verify_token)):
    """Call an MCP tool (external or Agent OS exposed).

    Body: {"tool_name": "agentos_get_screen", "arguments": {}}
    """
    if not _runtime:
        raise HTTPException(status_code=503, detail="Runtime not initialized")

    tool_name = body.get("tool_name", "")
    arguments = body.get("arguments", {})

    if not tool_name:
        raise HTTPException(status_code=400, detail="tool_name is required")

    # Check if it's an Agent OS tool
    if tool_name.startswith("agentos_") and _runtime.mcp_server_adapter:
        result = await _runtime.mcp_server_adapter.call_tool(tool_name, arguments)
        return result

    # Check if it's an external MCP tool
    if _runtime.mcp_client:
        try:
            result = await _runtime.mcp_client.call_tool(tool_name, arguments)
            return {"content": [{"type": "text", "text": str(result)}], "isError": False}
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found")


# ── Phase 4: Skill Marketplace Endpoints ───────────────────────────────────

@app.get("/api/marketplace/skills")
async def marketplace_list(query: str = "", tag: str = "",
                           token: bool = Depends(verify_token)):
    """List available skills in the marketplace."""
    if not _runtime or not _runtime.marketplace:
        return {"skills": [], "catalog_info": None}
    skills = _runtime.marketplace.list_available(query=query, tag=tag)
    return {
        "skills": [s.to_dict() for s in skills],
        "catalog_info": _runtime.marketplace.get_catalog_info(),
    }


@app.post("/api/marketplace/install/{skill_name}")
async def marketplace_install(skill_name: str,
                               token: bool = Depends(verify_token)):
    """Install a skill from the marketplace."""
    if not _runtime or not _runtime.marketplace:
        raise HTTPException(status_code=503, detail="Marketplace not available")
    result = _runtime.marketplace.install(skill_name)
    if result.get("status") == "installed":
        # Refresh skill registry
        _runtime.skill_registry.refresh()
    return result


@app.delete("/api/marketplace/uninstall/{skill_name}")
async def marketplace_uninstall(skill_name: str,
                                token: bool = Depends(verify_token)):
    """Uninstall a skill."""
    if not _runtime or not _runtime.marketplace:
        raise HTTPException(status_code=503, detail="Marketplace not available")
    result = _runtime.marketplace.uninstall(skill_name)
    if result.get("status") == "uninstalled":
        _runtime.skill_registry.refresh()
    return result


@app.get("/api/marketplace/installed")
async def marketplace_installed(token: bool = Depends(verify_token)):
    """List installed skills."""
    if not _runtime or not _runtime.marketplace:
        return {"installed": []}
    return {"installed": _runtime.marketplace.get_installed()}


# ── Phase 4: Web Remote Control ─────────────────────────────────────────────

@app.get("/webcontrol", response_class=HTMLResponse)
async def webcontrol_page():
    """Serve the web remote control HTML page."""
    html_path = _Path(__file__).resolve().parent.parent / "webcontrol" / "static" / "index.html"
    if html_path.exists():
        return HTMLResponse(html_path.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Web control page not found</h1>", status_code=404)


@app.websocket("/webcontrol/ws")
async def webcontrol_ws(ws: WebSocket):
    """WebSocket endpoint for web remote control clients (Phase 4).

    This is separate from the main /ws endpoint to distinguish remote
    web clients from local desktop clients.
    """
    if not _runtime or not _runtime.web_bridge:
        await ws.close(code=4004, reason="Web control not enabled")
        return

    await ws.accept()
    import secrets as _sec
    session_id = _sec.token_hex(8)

    from agentos.webcontrol.bridge import RemoteSession
    session = RemoteSession(
        session_id=session_id,
        ip_address=getattr(ws, 'client', None).host if hasattr(ws, 'client') and ws.client else "unknown",
    )
    _runtime.web_bridge._sessions[session_id] = session
    _runtime.web_bridge._ws_clients[session_id] = ws

    await ws.send_json({
        "type": "connected",
        "session_id": session_id,
        "server_info": _runtime.web_bridge._get_server_info(),
    })

    # Push initial screen state
    await _runtime.web_bridge._push_screen_state(session_id)

    try:
        while True:
            data = await ws.receive_json()
            await _runtime.web_bridge._handle_message(session_id, data)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Web control WebSocket error")
    finally:
        _runtime.web_bridge._sessions.pop(session_id, None)
        _runtime.web_bridge._ws_clients.pop(session_id, None)
        logger.info("Web control client disconnected: %s", session_id)


@app.get("/api/webcontrol/status")
async def webcontrol_status(token: bool = Depends(verify_token)):
    """Get web control bridge status."""
    if not _runtime or not _runtime.web_bridge:
        return {"enabled": False, "sessions": []}
    return {
        "enabled": CONFIG.webcontrol.web_enabled,
        **_runtime.web_bridge.get_stats(),
    }


# ── Phase 4: Multi-User Endpoints ───────────────────────────────────────────

class RegisterRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""


class LoginRequest(BaseModel):
    username: str
    password: str


# ── Web Search Endpoints ─────────────────────────────────────────────────────

class WebSearchRequest(BaseModel):
    query: str
    max_results: int = 8
    engine: str = "bing"


class WebFetchRequest(BaseModel):
    url: str
    max_chars: int = 8000


@app.post("/api/web/search")
async def web_search(req: WebSearchRequest, token: bool = Depends(verify_token)):
    """Search the web and return results (lightweight, no browser needed)."""
    if not _runtime:
        raise HTTPException(status_code=503, detail="Runtime not initialized")
    from agentos.core.models import TaskItem
    task = TaskItem(
        task_id=0, worker="web", action="search",
        params={"query": req.query, "max_results": req.max_results, "engine": req.engine},
        description=f"API search: {req.query[:50]}",
    )
    worker = _runtime.workers.get("web")
    if not worker:
        raise HTTPException(status_code=503, detail="Web worker not available")
    result = await worker.execute(task, _runtime.automator, _runtime.input_engine)
    return result.data if result.data else {"error": result.error}


@app.post("/api/web/fetch")
async def web_fetch(req: WebFetchRequest, token: bool = Depends(verify_token)):
    """Fetch a URL and extract clean text content."""
    if not _runtime:
        raise HTTPException(status_code=503, detail="Runtime not initialized")
    from agentos.core.models import TaskItem
    task = TaskItem(
        task_id=0, worker="web", action="fetch",
        params={"url": req.url, "max_chars": req.max_chars},
        description=f"API fetch: {req.url[:50]}",
    )
    worker = _runtime.workers.get("web")
    if not worker:
        raise HTTPException(status_code=503, detail="Web worker not available")
    result = await worker.execute(task, _runtime.automator, _runtime.input_engine)
    return result.data if result.data else {"error": result.error}


@app.post("/api/web/news")
async def web_news(req: WebSearchRequest, token: bool = Depends(verify_token)):
    """Search for recent news articles."""
    if not _runtime:
        raise HTTPException(status_code=503, detail="Runtime not initialized")
    from agentos.core.models import TaskItem
    task = TaskItem(
        task_id=0, worker="web", action="news",
        params={"query": req.query, "max_results": req.max_results},
        description=f"API news: {req.query[:50]}",
    )
    worker = _runtime.workers.get("web")
    if not worker:
        raise HTTPException(status_code=503, detail="Web worker not available")
    result = await worker.execute(task, _runtime.automator, _runtime.input_engine)
    return result.data if result.data else {"error": result.error}


# ── Money-Making API Endpoints ───────────────────────────────────────────────

class StockQuoteRequest(BaseModel):
    symbol: str


class CryptoQuoteRequest(BaseModel):
    symbol: str
    currency: str = "usd"


class ForexRequest(BaseModel):
    base: str = "USD"
    target: str = "CNY"


class ContentRequest(BaseModel):
    topic: str = ""
    keywords: str = ""
    platform: str = "xiaohongshu"
    product: str = ""
    skill: str = ""
    niche: str = ""
    count: int = 1


class FreelanceRequest(BaseModel):
    skills: str = ""
    niche: str = ""
    service: str = ""
    platforms: list = ["v2ex", "zhipin"]


async def _run_worker(worker_name: str, action: str, params: dict) -> dict:
    """Helper: run a worker and return its data."""
    if not _runtime:
        raise HTTPException(status_code=503, detail="Runtime not initialized")
    from agentos.core.models import TaskItem
    task = TaskItem(
        task_id=0, worker=worker_name, action=action,
        params=params, description=f"API {worker_name}:{action}",
    )
    worker = _runtime.workers.get(worker_name)
    if not worker:
        raise HTTPException(status_code=503, detail=f"{worker_name} worker not available")
    result = await worker.execute(task, _runtime.automator, _runtime.input_engine)
    return result.data if result.data else {"error": result.error}


@app.post("/api/finance/stock")
async def finance_stock(req: StockQuoteRequest, token: bool = Depends(verify_token)):
    """Get real-time stock quote."""
    return await _run_worker("finance", "stock_quote", {"symbol": req.symbol})


@app.post("/api/finance/crypto")
async def finance_crypto(req: CryptoQuoteRequest, token: bool = Depends(verify_token)):
    """Get cryptocurrency quote."""
    return await _run_worker("finance", "crypto_quote", {"symbol": req.symbol, "currency": req.currency})


@app.post("/api/finance/forex")
async def finance_forex(req: ForexRequest, token: bool = Depends(verify_token)):
    """Get forex exchange rate."""
    return await _run_worker("finance", "forex_quote", {"base": req.base, "target": req.target})


@app.get("/api/finance/market")
async def finance_market(token: bool = Depends(verify_token)):
    """Get market overview."""
    return await _run_worker("finance", "market_overview", {})


@app.post("/api/finance/signal")
async def finance_signal(req: StockQuoteRequest, token: bool = Depends(verify_token)):
    """Get trading signal for a stock."""
    return await _run_worker("finance", "trading_signal", {"symbol": req.symbol})


@app.post("/api/content/seo")
async def content_seo(req: ContentRequest, token: bool = Depends(verify_token)):
    """Generate SEO article."""
    return await _run_worker("content", "seo_article", {
        "topic": req.topic, "keywords": req.keywords, "word_count": 1500,
    })


@app.post("/api/content/social")
async def content_social(req: ContentRequest, token: bool = Depends(verify_token)):
    """Generate social media post."""
    return await _run_worker("content", "social_post", {
        "topic": req.topic, "platform": req.platform, "count": req.count,
    })


@app.post("/api/content/product")
async def content_product(req: ContentRequest, token: bool = Depends(verify_token)):
    """Generate product description."""
    return await _run_worker("content", "product_description", {
        "product": req.product, "features": req.keywords,
    })


@app.post("/api/content/ad")
async def content_ad(req: ContentRequest, token: bool = Depends(verify_token)):
    """Generate ad copy."""
    return await _run_worker("content", "ad_copy", {
        "product": req.product or req.topic, "platform": req.platform, "count": 3,
    })


@app.post("/api/content/topics")
async def content_topics(req: ContentRequest, token: bool = Depends(verify_token)):
    """Generate content topic ideas."""
    return await _run_worker("content", "topic_ideas", {
        "niche": req.niche, "count": 10,
    })


@app.post("/api/freelance/jobs")
async def freelance_jobs(req: FreelanceRequest, token: bool = Depends(verify_token)):
    """Scan freelance job opportunities."""
    return await _run_worker("freelance", "scan_jobs", {
        "skills": req.skills, "platforms": req.platforms, "max_results": 10,
    })


@app.post("/api/freelance/rate")
async def freelance_rate(req: FreelanceRequest, token: bool = Depends(verify_token)):
    """Analyze market rate for a skill."""
    return await _run_worker("freelance", "analyze_rate", {
        "skill": req.skills, "level": "intermediate",
    })


@app.post("/api/freelance/clients")
async def freelance_clients(req: FreelanceRequest, token: bool = Depends(verify_token)):
    """Find potential clients."""
    return await _run_worker("freelance", "find_clients", {
        "niche": req.niche, "services": req.service,
    })


@app.post("/api/freelance/price")
async def freelance_price(req: FreelanceRequest, token: bool = Depends(verify_token)):
    """Suggest pricing strategy."""
    return await _run_worker("freelance", "price_service", {
        "service": req.service or req.skills,
    })


# ── Knowledge Base Endpoints ───────────────────────────────────────────────

class KnowledgeAddRequest(BaseModel):
    title: str
    content: str
    category: str = "general"


class KnowledgeSearchRequest(BaseModel):
    query: str
    top_k: int = 5


class KnowledgeDeleteRequest(BaseModel):
    doc_id: int


class KnowledgeImportURLRequest(BaseModel):
    url: str
    category: str = "web"


class KnowledgeImportFileRequest(BaseModel):
    file_path: str
    category: str = "file"


@app.post("/api/knowledge/add")
async def knowledge_add(req: KnowledgeAddRequest, token: bool = Depends(verify_token)):
    """Add a document to the knowledge base."""
    return await _run_worker("knowledge", "add_document", {
        "title": req.title, "content": req.content, "category": req.category,
    })


@app.post("/api/knowledge/search")
async def knowledge_search(req: KnowledgeSearchRequest, token: bool = Depends(verify_token)):
    """Search the knowledge base using keyword matching."""
    return await _run_worker("knowledge", "search", {
        "query": req.query, "top_k": req.top_k,
    })


@app.get("/api/knowledge/list")
async def knowledge_list(category: str | None = None, token: bool = Depends(verify_token)):
    """List all documents, optionally filtered by category."""
    params: dict = {}
    if category:
        params["category"] = category
    return await _run_worker("knowledge", "list_docs", params)


@app.delete("/api/knowledge/delete")
async def knowledge_delete(req: KnowledgeDeleteRequest, token: bool = Depends(verify_token)):
    """Delete a document from the knowledge base by ID."""
    return await _run_worker("knowledge", "delete_doc", {"doc_id": req.doc_id})


@app.post("/api/knowledge/import_url")
async def knowledge_import_url(req: KnowledgeImportURLRequest, token: bool = Depends(verify_token)):
    """Import content from a URL into the knowledge base."""
    return await _run_worker("knowledge", "import_url", {
        "url": req.url, "category": req.category,
    })


@app.post("/api/knowledge/import_file")
async def knowledge_import_file(req: KnowledgeImportFileRequest, token: bool = Depends(verify_token)):
    """Import content from a text/markdown file into the knowledge base."""
    return await _run_worker("knowledge", "import_file", {
        "file_path": req.file_path, "category": req.category,
    })


# ── Custom Sub-Agent Management ─────────────────────────────────────────────

class CreateAgentRequest(BaseModel):
    name: str
    description: str = ""
    system_prompt: str = ""
    assigned_workers: list[str] = ["web"]
    model: str = ""
    temperature: float = 0.3

class UpdateAgentRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    assigned_workers: list[str] | None = None
    model: str | None = None
    temperature: float | None = None
    is_active: bool | None = None

class DelegateRequest(BaseModel):
    input: str

@app.get("/api/custom-agents")
async def list_custom_agents(token: bool = Depends(verify_token)):
    """List all custom sub-agents."""
    if not _runtime or not _runtime.custom_agent_manager:
        raise HTTPException(status_code=503, detail="Custom agent manager not available")
    agents = _runtime.custom_agent_manager.list_all()
    return {"agents": [a.to_dict() for a in agents], "total": len(agents)}

@app.post("/api/custom-agents")
async def create_custom_agent(req: CreateAgentRequest, token: bool = Depends(verify_token)):
    """Create a new custom sub-agent."""
    if not _runtime or not _runtime.custom_agent_manager:
        raise HTTPException(status_code=503, detail="Custom agent manager not available")
    try:
        agent = _runtime.custom_agent_manager.create(
            name=req.name,
            description=req.description,
            system_prompt=req.system_prompt,
            assigned_workers=req.assigned_workers,
            model=req.model,
            temperature=req.temperature,
        )
        return agent.to_dict()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/custom-agents/{agent_id}")
async def get_custom_agent(agent_id: str, token: bool = Depends(verify_token)):
    """Get details of a specific custom agent."""
    if not _runtime or not _runtime.custom_agent_manager:
        raise HTTPException(status_code=503, detail="Custom agent manager not available")
    agent = _runtime.custom_agent_manager.get(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent.to_dict()

@app.put("/api/custom-agents/{agent_id}")
async def update_custom_agent(agent_id: str, req: UpdateAgentRequest, token: bool = Depends(verify_token)):
    """Update a custom sub-agent."""
    if not _runtime or not _runtime.custom_agent_manager:
        raise HTTPException(status_code=503, detail="Custom agent manager not available")
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    agent = _runtime.custom_agent_manager.update(agent_id, **updates)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent.to_dict()

@app.delete("/api/custom-agents/{agent_id}")
async def delete_custom_agent(agent_id: str, token: bool = Depends(verify_token)):
    """Delete a custom sub-agent."""
    if not _runtime or not _runtime.custom_agent_manager:
        raise HTTPException(status_code=503, detail="Custom agent manager not available")
    deleted = _runtime.custom_agent_manager.delete(agent_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Agent not found")
    return {"status": "deleted", "agent_id": agent_id}

@app.post("/api/custom-agents/{agent_id}/execute")
async def execute_custom_agent(agent_id: str, req: DelegateRequest, token: bool = Depends(verify_token)):
    """Execute a custom sub-agent with user input."""
    if not _runtime or not _runtime.custom_agent_manager:
        raise HTTPException(status_code=503, detail="Custom agent manager not available")
    result = await _runtime.custom_agent_manager.execute(agent_id, req.input, _runtime)
    return result

@app.get("/api/custom-agents/workers/list")
async def list_available_workers(token: bool = Depends(verify_token)):
    """List all available workers that can be assigned to custom agents."""
    from agentos.agents.custom_manager import AVAILABLE_WORKERS
    worker_info = []
    for name in AVAILABLE_WORKERS:
        worker = _runtime.workers.get(name) if _runtime else None
        caps = getattr(worker, "capabilities", []) if worker else []
        worker_info.append({"name": name, "capabilities": caps})
    return {"workers": worker_info}


# ── Skill Management ────────────────────────────────────────────────────────

class CreateSkillRequest(BaseModel):
    name: str
    description: str
    body: str
    version: str = "1.0.0"
    author: str = "user"

class UpdateSkillRequest(BaseModel):
    description: str | None = None
    body: str | None = None
    version: str | None = None

@app.get("/api/skills/manage/list")
async def list_skills_detailed(token: bool = Depends(verify_token)):
    """List all skills with detailed management info."""
    if not _runtime or not _runtime.skill_manager:
        raise HTTPException(status_code=503, detail="Skill manager not available")
    return {"skills": _runtime.skill_manager.list_skills_detailed()}

@app.post("/api/skills/manage/create")
async def create_skill(req: CreateSkillRequest, token: bool = Depends(verify_token)):
    """Create a new custom skill."""
    if not _runtime or not _runtime.skill_manager:
        raise HTTPException(status_code=503, detail="Skill manager not available")
    result = _runtime.skill_manager.create_skill(
        name=req.name, description=req.description, body=req.body,
        version=req.version, author=req.author,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result

@app.put("/api/skills/manage/{name}")
async def update_skill(name: str, req: UpdateSkillRequest, token: bool = Depends(verify_token)):
    """Update an existing skill."""
    if not _runtime or not _runtime.skill_manager:
        raise HTTPException(status_code=503, detail="Skill manager not available")
    result = _runtime.skill_manager.update_skill(
        name=name, description=req.description, body=req.body, version=req.version,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result

@app.delete("/api/skills/manage/{name}")
async def delete_skill(name: str, token: bool = Depends(verify_token)):
    """Delete a custom skill."""
    if not _runtime or not _runtime.skill_manager:
        raise HTTPException(status_code=503, detail="Skill manager not available")
    result = _runtime.skill_manager.delete_skill(name)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result

@app.get("/api/skills/manage/{name}/body")
async def get_skill_body(name: str, token: bool = Depends(verify_token)):
    """Get the full body content of a skill."""
    if not _runtime or not _runtime.skill_manager:
        raise HTTPException(status_code=503, detail="Skill manager not available")
    result = _runtime.skill_manager.get_skill_body(name)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.post("/api/skills/manage/upload")
async def upload_skill_file(file: UploadFile = File(...), token: bool = Depends(verify_token)):
    """Upload and import a skill from a .md or .zip file."""
    if not _runtime or not _runtime.skill_manager:
        raise HTTPException(status_code=503, detail="Skill manager not available")

    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    # Read file data
    file_data = await file.read()

    # Limit file size to 10MB
    if len(file_data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large (max 10MB)")

    result = _runtime.skill_manager.import_file(file.filename, file_data)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


# ── Vibe Coding ─────────────────────────────────────────────────────────────

class VibeCodingRequest(BaseModel):
    request: str
    project_root: str = ""

@app.post("/api/vibe-coding/execute")
async def vibe_coding_execute(req: VibeCodingRequest, token: bool = Depends(verify_token)):
    """Execute an autonomous coding task."""
    if not _runtime or not _runtime.vibe_coding_agent:
        raise HTTPException(status_code=503, detail="Vibe coding agent not available")
    result = await _runtime.vibe_coding_agent.execute(req.request, req.project_root)
    return result

class CodeActionRequest(BaseModel):
    action: str
    params: dict = {}

@app.post("/api/code/execute")
async def code_execute(req: CodeActionRequest, token: bool = Depends(verify_token)):
    """Execute a single code worker action directly."""
    if not _runtime or not _runtime.workers.get("code"):
        raise HTTPException(status_code=503, detail="Code worker not available")
    from agentos.core.models import TaskItem
    task = TaskItem(task_id=0, worker="code", action=req.action, params=req.params)
    result = await _runtime.workers["code"].execute(task, None, None)
    return {
        "success": result.success,
        "description": result.description,
        "data": result.data,
        "error": result.error,
    }

@app.post("/api/code/project-root")
async def set_project_root(req: dict, token: bool = Depends(verify_token)):
    """Set the current project root for code operations."""
    if not _runtime or not _runtime.workers.get("code"):
        raise HTTPException(status_code=503, detail="Code worker not available")
    root = req.get("project_root", "")
    if not root:
        raise HTTPException(status_code=400, detail="Missing project_root")
    _runtime.workers["code"].set_project_root(root)
    return {"status": "ok", "project_root": root}


@app.post("/api/users/register")
async def user_register(req: RegisterRequest):
    """Register a new user account."""
    if not _runtime or not _runtime.user_manager:
        raise HTTPException(status_code=503, detail="Multi-user mode not enabled")
    result = _runtime.user_manager.register(req.username, req.password, req.display_name)
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@app.post("/api/users/login")
async def user_login(req: LoginRequest):
    """Login and get a session token."""
    if not _runtime or not _runtime.user_manager:
        raise HTTPException(status_code=503, detail="Multi-user mode not enabled")
    result = _runtime.user_manager.login(req.username, req.password)
    if result.get("status") == "error":
        raise HTTPException(status_code=401, detail=result["error"])
    return result


@app.post("/api/users/logout")
async def user_logout(token: bool = Depends(verify_token)):
    """Logout the current session."""
    if not _runtime or not _runtime.user_manager:
        return {"status": "ok"}
    # Extract user token from request
    return {"status": "ok"}


@app.get("/api/users/me")
async def user_info(token: bool = Depends(verify_token)):
    """Get current user info (placeholder — uses local token system)."""
    return {
        "username": "local",
        "display_name": "Local User",
        "multi_user_enabled": CONFIG.multi_user.multi_user_enabled,
    }


@app.get("/api/users/stats")
async def user_stats(token: bool = Depends(verify_token)):
    """Get user system statistics (admin)."""
    if not _runtime or not _runtime.user_manager:
        return {"enabled": False}
    return _runtime.user_manager.get_stats()


# ── WebSocket Endpoint ─────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    """Main WebSocket for real-time communication with frontend.
    
    Security: Validates auth token in query parameter on connection.
    """
    # Verify auth token from query parameter
    token = ws.query_params.get("token", "")
    if token != _LOCAL_TOKEN:
        await ws.close(code=4003, reason="Unauthorized")
        logger.warning("WebSocket connection rejected: invalid token")
        return

    await _runtime.server_bridge.connect(ws)
    try:
        while True:
            data = await ws.receive_json()
            msg_type = data.get("type", "")

            if msg_type == "command":
                text = data.get("text", "")
                # Run command asynchronously with error handling
                task = asyncio.create_task(_handle_command(text))
                task.add_done_callback(_task_done_callback)

            elif msg_type == "voice_data":
                audio_b64 = data.get("audio_b64", "")
                import base64
                audio_bytes = base64.b64decode(audio_b64) if audio_b64 else b""
                asyncio.create_task(_handle_voice(audio_bytes))

            elif msg_type == "confirm_response":
                task_id = data.get("task_id", "")
                confirmed = data.get("confirmed", False)
                logger.info("Confirmation for task %s: %s", task_id, confirmed)
                # Pass confirmation to coordinator (Phase 3)
                _runtime.coordinator.respond_confirmation(int(task_id) if str(task_id).isdigit() else 0, confirmed)

            elif msg_type == "control":
                action = data.get("action", "")
                if action == "pause":
                    await _runtime.coordinator.pause()
                elif action == "resume":
                    await _runtime.coordinator.resume()
                elif action == "cancel":
                    await _runtime.coordinator.cancel()

            elif msg_type == "steer":
                instruction = data.get("text", "")
                await _runtime.coordinator.steer(instruction)

    except WebSocketDisconnect:
        _runtime.server_bridge.disconnect(ws)
    except Exception:
        logger.exception("WebSocket error")
        _runtime.server_bridge.disconnect(ws)


async def _handle_command(text: str) -> None:
    """Handle a text command from WebSocket."""
    try:
        result = await _runtime.run_command(text)
        await _runtime.server_bridge.push(WSMessage(
            type="task_complete",
            data=result,
        ))
    except Exception as e:
        logger.exception("Command handling failed: %s", text[:100])
        await _runtime.server_bridge.push(WSMessage(
            type="task_complete",
            data={"status": "error", "error": str(e)},
        ))


def _task_done_callback(task: asyncio.Task) -> None:
    """Log unhandled exceptions from background tasks."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        logger.error("Background task failed: %s", exc, exc_info=exc)


async def _handle_voice(audio_bytes: bytes) -> None:
    """Handle voice data from WebSocket."""
    await _runtime.server_bridge.push(WSMessage(
        type="voice_status",
        data={"status": "transcribing"},
    ))
    text = await _runtime.transcribe_audio(audio_bytes)
    await _runtime.server_bridge.push(WSMessage(
        type="voice_result",
        data={"text": text},
    ))
