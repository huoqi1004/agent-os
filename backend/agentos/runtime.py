"""Agent OS Runtime: central singleton connecting all subsystems."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from agentos.config import CONFIG
from agentos.platform import get_platform, create_automator, create_input, create_perception
from agentos.core.state_machine import StateMachine
from agentos.core.models import TaskStatus
from agentos.llm.deepseek import DeepSeekClient
from agentos.supervisor.supervisor import SupervisorAgent
from agentos.agents.reviewer import ReviewerAgent
from agentos.agents.coordinator import MultiAgentCoordinator
from agentos.orchestrator.loop import TaskOrchestrator
from agentos.workers.app_worker import AppWorker
from agentos.workers.input_worker import InputWorker
from agentos.workers.uia_worker import UIAWorker
from agentos.workers.browser_worker import BrowserWorker
from agentos.workers.web_worker import WebWorker
from agentos.workers.finance_worker import FinanceWorker
from agentos.workers.content_worker import ContentWorker
from agentos.workers.freelance_worker import FreelanceWorker
from agentos.workers.knowledge_worker import KnowledgeWorker
from agentos.workers.custom_worker import CustomWorker
from agentos.workers.code_worker import CodeWorker
from agentos.memory import MemoryManager
from agentos.skills.registry import SkillRegistry
from agentos.skills.converter import SkillToolConverter
from agentos.plugins.manager import PluginManager
from agentos.plugins.security_audit import SecurityAuditPlugin
from agentos.plugins.logger import LoggingPlugin
from agentos.voice.stt import STTEngine
from agentos.voice.tts import TTSEngine
from agentos.observability.tracer import ExecutionTracer

logger = logging.getLogger(__name__)


class AgentOSRuntime:
    """Central runtime singleton — the "brain bus" connecting all layers.

    Lifecycle:
    1. Load config → 2. Init LLM → 3. Init Automator → 4. Init Workers →
    5. Init Memory → 6. Init Voice → 7. Init Multi-Agent + MCP + Tracer → 8. Ready
    """

    _instance: "AgentOSRuntime | None" = None

    def __init__(self) -> None:
        self.platform = get_platform()
        logger.info("Agent OS starting on platform: %s", self.platform)

        # Conversation history (multi-turn context)
        self._conversation_history: list[dict] = []

        # Ensure directories
        CONFIG.ensure_dirs()

        # Core
        self.automator = create_automator()
        self.input_engine = create_input()
        self.perception = create_perception()
        # Inject automator into perception
        if hasattr(self.perception, '_automator'):
            self.perception._automator = self.automator

        self.state_machine = StateMachine(TaskStatus.IDLE)

        # LLM
        self.llm = DeepSeekClient()

        # Memory
        self.memory = MemoryManager(CONFIG, self.llm)

        # Supervisor + Reviewer + Orchestrator (Phase 1-2)
        self.supervisor = SupervisorAgent(self.llm)
        self.supervisor.set_runtime(self)
        self.reviewer = ReviewerAgent(self.llm)
        self.orchestrator = TaskOrchestrator(self)

        # VLM Perception (Phase 2: multimodal verification)
        from agentos.perception.vlm import VLMPerception
        self.vlm = VLMPerception(self.llm)

        # Workers
        self.workers = {
            "app": AppWorker(),
            "input": InputWorker(),
            "uia": UIAWorker(),
            "browser": BrowserWorker(),
            "web": WebWorker(),
            "finance": FinanceWorker(),
            "content": ContentWorker(runtime=self),
            "freelance": FreelanceWorker(runtime=self),
            "knowledge": KnowledgeWorker(),
            "custom": CustomWorker(),
            "code": CodeWorker(),
        }

        # Skills
        self.skill_registry = SkillRegistry(CONFIG.skills_dir)
        self.skill_registry.scan()
        self.skill_converter = SkillToolConverter(self.skill_registry)

        # Skill Manager (create/delete/update custom skills)
        from agentos.skills.skill_manager import SkillManager
        self.skill_manager = SkillManager(self.skill_registry)

        # Custom Agent Manager (user-defined sub-agents)
        from agentos.agents.custom_manager import CustomAgentManager
        self.custom_agent_manager = CustomAgentManager(
            CONFIG.data_dir / "custom_agents.db"
        )

        # Inject runtime into CustomWorker for delegation
        self.workers["custom"].set_runtime(self)

        # Vibe Coding Agent
        from agentos.agents.vibe_coding import VibeCodingAgent
        self.vibe_coding_agent = VibeCodingAgent(self)

        # Plugins
        self.plugin_manager = PluginManager()
        self.plugin_manager.register_plugin("security", SecurityAuditPlugin())
        self.plugin_manager.register_plugin("logger", LoggingPlugin())

        # Voice
        self.stt = STTEngine(CONFIG.voice.stt_model)
        self.tts = TTSEngine(
            voice=CONFIG.voice.tts_voice,
            rate=CONFIG.voice.tts_rate,
            volume=CONFIG.voice.tts_volume,
        )

        # Server bridge (set by FastAPI server)
        self.server_bridge = None

        # ── Phase 3: Multi-Agent Coordinator ──
        self.coordinator = MultiAgentCoordinator(self)

        # ── Phase 3: Execution Tracer (observability) ──
        self.tracer = ExecutionTracer(self.memory.store)
        # Wire tracer to push events via WebSocket
        self._setup_tracer_ws()

        # ── Phase 3: MCP (Model Context Protocol) ──
        self._init_mcp()

        # ── Phase 4: Skill Marketplace ──
        self._init_marketplace()

        # ── Phase 4: Web Remote Control ──
        self._init_webcontrol()

        # ── Phase 4: Multi-User Management ──
        self._init_multi_user()

        # Preload sentence-transformers model in background (non-blocking)
        self.memory.semantic.preload_encoder()

        logger.info("Agent OS v2.0 runtime initialized. Workers: %s, Agents: [planner, executor, reviewer]",
                     list(self.workers.keys()))

    def _setup_tracer_ws(self) -> None:
        """Wire tracer events to WebSocket for real-time observability."""
        # The callback will be set up when server_bridge is connected
        # For now, store a reference that the server can wire up
        self._tracer_ws_ready = False

        def tracer_callback(event_type: str, data: dict) -> None:
            """Push trace events to connected frontend clients."""
            if self.server_bridge and self._tracer_ws_ready:
                import asyncio
                from agentos.core.models import WSMessage
                try:
                    loop = asyncio.get_event_loop()
                    if loop.is_running():
                        asyncio.ensure_future(self.server_bridge.push(WSMessage(
                            type=f"trace_{event_type}",
                            data=data,
                        )))
                except Exception:
                    pass

        self.tracer.set_ws_callback(tracer_callback)

    def enable_tracer_ws(self) -> None:
        """Called by server after bridge is ready."""
        self._tracer_ws_ready = True

    def _init_mcp(self) -> None:
        """Initialize MCP client and server adapter (Phase 3)."""
        self.mcp_client = None
        self.mcp_server_adapter = None

        if CONFIG.mcp.mcp_enabled:
            from agentos.mcp.client import MCPClient
            from agentos.mcp.server_adapter import MCPServerAdapter

            self.mcp_client = MCPClient()

            # Register configured external MCP servers
            for server_cfg in CONFIG.mcp.mcp_servers:
                self.mcp_client.register_server(
                    name=server_cfg.get("name", "unnamed"),
                    command=server_cfg.get("command", ""),
                    args=server_cfg.get("args", []),
                    env=server_cfg.get("env", {}),
                    url=server_cfg.get("url", ""),
                )
            logger.info("MCP client initialized with %d server(s) configured",
                        len(CONFIG.mcp.mcp_servers))

            # Server adapter (exposes Agent OS tools to MCP clients)
            self.mcp_server_adapter = MCPServerAdapter(self)
            logger.info("MCP server adapter initialized, %d tools exposed",
                        len(self.mcp_server_adapter.list_tools().tools))
        else:
            logger.info("MCP disabled (enable via AGENTOS_MCP_ENABLED=true)")

    async def connect_mcp_servers(self) -> dict[str, bool]:
        """Connect to all registered MCP servers (async, call on startup)."""
        if self.mcp_client:
            return await self.mcp_client.connect_all()
        return {}

    def _init_marketplace(self) -> None:
        """Initialize the skill marketplace (Phase 4)."""
        self.marketplace = None
        if CONFIG.marketplace.marketplace_enabled:
            from agentos.marketplace.registry import SkillMarketplace
            self.marketplace = SkillMarketplace(
                CONFIG.skills_dir,
                registry_url=CONFIG.marketplace.registry_url,
            )
            logger.info("Skill marketplace initialized")
        else:
            logger.info("Skill marketplace disabled")

    def _init_webcontrol(self) -> None:
        """Initialize web remote control bridge (Phase 4)."""
        self.web_bridge = None
        if CONFIG.webcontrol.web_enabled:
            from agentos.webcontrol.bridge import WebControlBridge
            self.web_bridge = WebControlBridge(self)
            self.web_bridge.configure(
                password=CONFIG.webcontrol.web_password,
                allow_control=CONFIG.webcontrol.web_allow_control,
                screen_interval=CONFIG.webcontrol.web_screen_interval,
            )
            logger.info("Web remote control enabled (password=%s)",
                        "set" if CONFIG.webcontrol.web_password else "none")
        else:
            logger.info("Web remote control disabled (enable via AGENTOS_WEB_ENABLED=true)")

    def _init_multi_user(self) -> None:
        """Initialize multi-user management (Phase 4)."""
        self.user_manager = None
        if CONFIG.multi_user.multi_user_enabled:
            from agentos.users.manager import UserManager
            self.user_manager = UserManager(CONFIG.multi_user.users_db_path)
            logger.info("Multi-user mode enabled")
        else:
            logger.info("Multi-user mode disabled (single-user)")

    @classmethod
    def get_instance(cls) -> "AgentOSRuntime":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        cls._instance = None

    async def run_command(self, text: str) -> dict:
        """Main entry: run a user command through the full pipeline.

        Phase 3: Uses MultiAgentCoordinator for enhanced multi-agent workflow
        with tracing. Falls back to TaskOrchestrator if coordinator fails.
        Phase 5: Maintains conversation context across commands.
        """
        logger.info("Run command: %s", text[:100])

        # Add user message to conversation history
        self._add_to_history("user", text)

        # Start trace
        trace_id = self.tracer.start_trace(text)

        try:
            # Use the multi-agent coordinator (Phase 3)
            result = await self.coordinator.run(text)

            # End trace
            from agentos.observability.tracer import SpanStatus
            status = SpanStatus.COMPLETED if result.get("status") == "completed" else SpanStatus.ERROR
            self.tracer.end_trace(trace_id, status, result.get("error", ""))

            # Add assistant response to conversation history
            if result.get("status") == "completed":
                summary = self._format_result_summary(result)
                self._add_to_history("assistant", summary)

            return result
        except Exception as e:
            from agentos.observability.tracer import SpanStatus
            self.tracer.end_trace(trace_id, SpanStatus.ERROR, str(e))
            self._add_to_history("assistant", f"Error: {str(e)[:200]}")
            raise

    # ── Conversation History (Phase 5: multi-turn context) ──────

    _MAX_HISTORY = 20  # Keep last 20 messages (10 turns)

    def _add_to_history(self, role: str, content: str) -> None:
        """Add a message to the conversation history."""
        self._conversation_history.append({
            "role": role,
            "content": content[:2000],  # Truncate to prevent token overflow
            "timestamp": time.time(),
        })
        # Trim history if too long
        if len(self._conversation_history) > self._MAX_HISTORY:
            self._conversation_history = self._conversation_history[-self._MAX_HISTORY:]

    def get_conversation_history(self) -> list[dict]:
        """Return conversation history for LLM context injection."""
        return self._conversation_history.copy()

    def clear_conversation_history(self) -> None:
        """Clear conversation history (e.g. when starting a new session)."""
        self._conversation_history.clear()

    def _format_result_summary(self, result: dict) -> str:
        """Format a task result as a concise summary for conversation history."""
        parts = []
        parts.append(f"任务{result.get('status', 'unknown')}")

        total = result.get("total_steps", 0)
        completed = result.get("completed_steps", 0)
        if total:
            parts.append(f"({completed}/{total}步)")

        # Include brief descriptions of what was done
        steps = result.get("steps", [])
        if steps:
            step_descs = []
            for s in steps[:5]:
                desc = s.get("description", "")
                status = "✓" if s.get("status") else "✗"
                if desc:
                    step_descs.append(f"{status}{desc[:40]}")
            if step_descs:
                parts.append(" | ".join(step_descs))

        return " ".join(parts)

    async def tts_speak(self, text: str) -> None:
        """Speak text via TTS (convenience method)."""
        await self.tts.speak(text)

    async def transcribe_audio(self, audio_bytes: bytes, sample_rate: int = 16000) -> str:
        """Transcribe audio via STT (convenience method)."""
        return await self.stt.transcribe(audio_bytes, sample_rate)

    def get_stats(self) -> dict:
        """Return runtime statistics."""
        return {
            "platform": self.platform,
            "workers": list(self.workers.keys()),
            "skills_count": self.skill_registry.count(),
            "memory_stats": self.memory.get_stats(),
            "plugins": self.plugin_manager.get_registered_plugins(),
            "tracer_stats": self.tracer.get_stats(),
            "mcp_enabled": CONFIG.mcp.mcp_enabled,
            "mcp_servers": self.mcp_client.get_status() if self.mcp_client else [],
            "mcp_tools_exposed": len(self.mcp_server_adapter.list_tools().tools) if self.mcp_server_adapter else 0,
            "marketplace_enabled": CONFIG.marketplace.marketplace_enabled,
            "marketplace_info": self.marketplace.get_catalog_info() if self.marketplace else None,
            "webcontrol_enabled": CONFIG.webcontrol.web_enabled,
            "webcontrol_sessions": self.web_bridge.get_session_count() if self.web_bridge else 0,
            "multi_user_enabled": CONFIG.multi_user.multi_user_enabled,
            "user_stats": self.user_manager.get_stats() if self.user_manager else None,
        }
