"""Global configuration for Agent OS."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

_BASE_DIR = Path(__file__).resolve().parent  # agentos package dir


@dataclass
class LLMConfig:
    """LLM provider configuration."""
    provider: Literal["deepseek", "openai"] = "deepseek"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    temperature: float = 0.1
    max_tokens: int = 4096
    fallback_model: str = ""  # empty = same model


@dataclass
class OllamaConfig:
    """Ollama local LLM configuration (edge node in edge-cloud collaboration).

    The cloud model (DeepSeek) handles complex planning; Ollama runs a smaller
    model locally for lightweight verification, TTS text generation and failure
    analysis. Disabled by default - enable once Ollama is installed locally.
    """
    ollama_enabled: bool = False                              # default off; user enables when Ollama is installed
    ollama_url: str = "http://127.0.0.1:11434/v1"             # Ollama OpenAI-compatible endpoint
    ollama_model: str = "qwen2.5:7b"                          # smaller local model for edge tasks
    ollama_timeout: float = 60.0                              # local inference can be slower than cloud


@dataclass
class AutomationConfig:
    """Automation settings."""
    action_interval: float = 0.2       # seconds between actions
    timeout: int = 30                    # seconds
    enable_confirmations: bool = True    # sensitive action confirmations
    save_screenshots: bool = False       # save screenshots per step
    screenshot_dir: str = str(_BASE_DIR / "screenshots")
    show_cursor_trace: bool = False      # show mouse movement trace
    highlight_target: bool = False       # highlight target widget before action


@dataclass
class VoiceConfig:
    """Voice settings."""
    stt_model: Literal["tiny", "base", "small", "medium"] = "base"
    stt_hotkey: str = "ctrl+alt+v"
    voice_threshold_ms: int = 300        # long-press threshold for space bar
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_rate: float = 1.0
    tts_volume: float = 1.0
    silent_mode: bool = False            # disable TTS playback
    voice_input_method: Literal["long_press_space", "hotkey"] = "long_press_space"
    long_press_only_when_overlay_visible: bool = True


@dataclass
class ServerConfig:
    """FastAPI server settings."""
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass
class MCPConfig:
    """MCP (Model Context Protocol) configuration.

    Phase 3 (v1.0): Enables connection to external MCP servers for tool
    discovery, and exposes Agent OS capabilities to external MCP clients.
    """
    mcp_enabled: bool = False                    # master switch
    mcp_servers: list[dict] = field(default_factory=list)  # [{name, command, args, env}]
    mcp_server_port: int = 8766                  # port for Agent OS MCP server (future SSE)


@dataclass
class MarketplaceConfig:
    """Skill marketplace configuration.

    Phase 4 (v2.0): Enables skill discovery, installation, and management
    from a local or remote catalog.
    """
    marketplace_enabled: bool = True             # marketplace is on by default
    registry_url: str = ""                       # remote registry URL (empty = local catalog)


@dataclass
class WebControlConfig:
    """Web remote control configuration.

    Phase 4 (v2.0): Enables browser-based remote control of Agent OS.
    """
    web_enabled: bool = False                    # master switch for web remote control
    web_password: str = ""                       # password for remote access (empty = no auth)
    web_allow_control: bool = True               # allow remote clients to send commands
    web_screen_interval: float = 2.0              # seconds between screen state updates


@dataclass
class MultiUserConfig:
    """Multi-user configuration.

    Phase 4 (v2.0): Enables multiple user accounts with separate sessions.
    """
    multi_user_enabled: bool = True              # master switch (enabled for unified UI)
    users_db_path: Path = field(default_factory=lambda: _BASE_DIR / "data" / "users.db")


@dataclass
class AppConfig:
    """Top-level application configuration."""
    llm: LLMConfig = field(default_factory=LLMConfig)
    ollama: OllamaConfig = field(default_factory=OllamaConfig)
    automation: AutomationConfig = field(default_factory=AutomationConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    mcp: MCPConfig = field(default_factory=MCPConfig)
    marketplace: MarketplaceConfig = field(default_factory=MarketplaceConfig)
    webcontrol: WebControlConfig = field(default_factory=WebControlConfig)
    multi_user: MultiUserConfig = field(default_factory=MultiUserConfig)

    # Paths
    data_dir: Path = field(default=_BASE_DIR / "data")
    memory_db_path: Path = field(default_factory=lambda: _BASE_DIR / "data" / "memory.db")
    session_db_path: Path = field(default_factory=lambda: _BASE_DIR / "data" / "sessions.db")
    skills_dir: Path = field(default=_BASE_DIR / "skills" / "builtins")
    context_dir: Path = field(default=_BASE_DIR / "context")
    logs_dir: Path = field(default=_BASE_DIR / "logs")
    knowledge_base_dir: Path = field(default_factory=lambda: _BASE_DIR / "data" / "knowledge_base")

    def ensure_dirs(self) -> None:
        """Create all required directories."""
        for d in (self.data_dir, self.skills_dir, self.context_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        if self.automation.save_screenshots:
            Path(self.automation.screenshot_dir).mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Convenience helpers
# ---------------------------------------------------------------------------

def _load_env_file() -> None:
    """Load .env file from backend directory."""
    env_path = _BASE_DIR.parent / ".env"
    if not env_path.exists():
        env_path = _BASE_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


_load_env_file()


def load_config() -> AppConfig:
    """Load config from environment variables or defaults."""
    cfg = AppConfig()
    cfg.llm.api_key = os.environ.get("AGENTOS_API_KEY", cfg.llm.api_key)
    cfg.llm.base_url = os.environ.get("AGENTOS_BASE_URL", cfg.llm.base_url)
    cfg.llm.model = os.environ.get("AGENTOS_MODEL", cfg.llm.model)
    cfg.server.host = os.environ.get("AGENTOS_HOST", cfg.server.host)
    cfg.server.port = int(os.environ.get("AGENTOS_PORT", cfg.server.port))

    # Ollama local edge-model configuration (edge-cloud collaboration)
    cfg.ollama.ollama_enabled = os.environ.get(
        "AGENTOS_OLLAMA_ENABLED", ""
    ).strip().lower() in ("1", "true", "yes", "on")
    cfg.ollama.ollama_url = os.environ.get("AGENTOS_OLLAMA_URL", cfg.ollama.ollama_url)
    cfg.ollama.ollama_model = os.environ.get("AGENTOS_OLLAMA_MODEL", cfg.ollama.ollama_model)
    if os.environ.get("AGENTOS_OLLAMA_TIMEOUT"):
        cfg.ollama.ollama_timeout = float(os.environ["AGENTOS_OLLAMA_TIMEOUT"])

    # MCP configuration (Phase 3)
    cfg.mcp.mcp_enabled = os.environ.get(
        "AGENTOS_MCP_ENABLED", ""
    ).strip().lower() in ("1", "true", "yes", "on")
    if os.environ.get("AGENTOS_MCP_SERVER_PORT"):
        cfg.mcp.mcp_server_port = int(os.environ["AGENTOS_MCP_SERVER_PORT"])
    # Parse MCP servers from env: AGENTOS_MCP_SERVERS='[{"name":"fs","command":"npx","args":["..."]}]'
    if os.environ.get("AGENTOS_MCP_SERVERS"):
        try:
            cfg.mcp.mcp_servers = json.loads(os.environ["AGENTOS_MCP_SERVERS"])
        except (json.JSONDecodeError, TypeError):
            pass

    # Phase 4: Marketplace configuration
    cfg.marketplace.marketplace_enabled = os.environ.get(
        "AGENTOS_MARKETPLACE_ENABLED", "true"
    ).strip().lower() in ("1", "true", "yes", "on")
    cfg.marketplace.registry_url = os.environ.get(
        "AGENTOS_MARKETPLACE_URL", cfg.marketplace.registry_url
    )

    # Phase 4: Web remote control configuration
    cfg.webcontrol.web_enabled = os.environ.get(
        "AGENTOS_WEB_ENABLED", ""
    ).strip().lower() in ("1", "true", "yes", "on")
    cfg.webcontrol.web_password = os.environ.get(
        "AGENTOS_WEB_PASSWORD", cfg.webcontrol.web_password
    )
    cfg.webcontrol.web_allow_control = os.environ.get(
        "AGENTOS_WEB_ALLOW_CONTROL", "true"
    ).strip().lower() in ("1", "true", "yes", "on")
    if os.environ.get("AGENTOS_WEB_SCREEN_INTERVAL"):
        cfg.webcontrol.web_screen_interval = float(
            os.environ["AGENTOS_WEB_SCREEN_INTERVAL"]
        )

    # Phase 4: Multi-user configuration
    _mu = os.environ.get("AGENTOS_MULTI_USER_ENABLED", "").strip().lower()
    if _mu:
        cfg.multi_user.multi_user_enabled = _mu in ("1", "true", "yes", "on")

    return cfg


# Singleton instance
CONFIG = load_config()
