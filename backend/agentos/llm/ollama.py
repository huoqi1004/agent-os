"""Ollama local LLM client for edge-cloud collaboration.

In the edge-cloud collaboration design the cloud model (DeepSeek) handles
expensive reasoning (Supervisor / planning) while this lightweight local
client offloads simpler tasks to a model running on the user's own machine
through Ollama's OpenAI-compatible API:

  * Reviewer-style verification of planned steps
  * TTS narration / spoken-feedback text generation
  * Failure analysis and lightweight summarisation

The public surface mirrors :class:`agentos.llm.deepseek.DeepSeekClient`
so the two clients are interchangeable from the caller's perspective; the
only difference is *where* the inference runs (cloud vs. edge).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from agentos.config import CONFIG

logger = logging.getLogger(__name__)

# Fallbacks used when the corresponding CONFIG value is empty/unset.
_DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"
_DEFAULT_MODEL = "qwen2.5:7b"
_DEFAULT_TIMEOUT = 60.0  # local inference can be slower than cloud

# Ollama ignores the API key, but the openai SDK requires a non-empty value.
_OLLAMA_API_KEY = "ollama"

# Import openai connection-error types lazily so this module still imports
# (and can report a helpful message) when the openai package is absent.
try:
    from openai import APIConnectionError as _APIConnectionError
    from openai import APITimeoutError as _APITimeoutError

    _CONN_ERRORS: tuple = (_APIConnectionError, _APITimeoutError)
except Exception:  # pragma: no cover - openai not installed yet
    _CONN_ERRORS = ()


class OllamaClient:
    """OpenAI-compatible client targeting a local Ollama server.

    Shares the same interface as :class:`DeepSeekClient`
    (``chat_completion`` / ``plan_task`` / ``steer`` / ``consolidate_memory``)
    so callers can swap between cloud and edge inference transparently.
    """

    def __init__(self) -> None:
        self._client = None
        self._init_client()

    # ------------------------------------------------------------------
    # Configuration accessors (read from CONFIG with fallbacks)
    # ------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return CONFIG.ollama.ollama_url or _DEFAULT_BASE_URL

    @property
    def model(self) -> str:
        return CONFIG.ollama.ollama_model or _DEFAULT_MODEL

    @property
    def timeout(self) -> float:
        return CONFIG.ollama.ollama_timeout or _DEFAULT_TIMEOUT

    # ------------------------------------------------------------------
    # Client lifecycle
    # ------------------------------------------------------------------
    def _init_client(self) -> None:
        """(Re)create the underlying OpenAI client pointed at Ollama.

        Safe to call repeatedly for re-initialisation, e.g. after the user
        toggles ``ollama_enabled`` or changes ``ollama_url`` at runtime.
        """
        try:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=_OLLAMA_API_KEY,
                base_url=self.base_url,
                timeout=self.timeout,
            )
            if not CONFIG.ollama.ollama_enabled:
                logger.info(
                    "Ollama client initialised against %s but is disabled in "
                    "config (ollama_enabled=False). Enable it once Ollama is "
                    "installed and 'ollama serve' is running.",
                    self.base_url,
                )
            else:
                logger.debug(
                    "Ollama client ready: base_url=%s model=%s timeout=%ss",
                    self.base_url, self.model, self.timeout,
                )
        except ImportError:
            logger.error("openai package not installed. Run: pip install openai")
            self._client = None
        except Exception as e:
            logger.error("Failed to init Ollama client: %s", e)
            self._client = None

    def _get_client(self):
        if self._client is None:
            self._init_client()
        return self._client

    # ------------------------------------------------------------------
    # Public API (mirrors DeepSeekClient)
    # ------------------------------------------------------------------
    def chat_completion(
        self,
        messages: list[dict[str, str]],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> dict[str, Any] | str:
        """Send a chat completion request to the local Ollama model.

        Returns parsed dict if ``json_mode=True`` otherwise raw text.
        Any connection problem (e.g. Ollama not running) yields
        ``{"error": ...}`` instead of raising.
        """
        if not CONFIG.ollama.ollama_enabled:
            return {"error": "Ollama is not enabled in config (ollama_enabled=False)."}

        client = self._get_client()
        if not client:
            return {"error": "Ollama client not initialised"}

        extra = {"response_format": {"type": "json_object"}} if json_mode else {}

        all_messages: list[dict[str, str]] = []
        if system_prompt:
            all_messages.append({"role": "system", "content": system_prompt})
        all_messages.extend(messages)

        try:
            resp = client.chat.completions.create(
                model=self.model,
                messages=all_messages,
                temperature=temperature if temperature is not None else CONFIG.llm.temperature,
                max_tokens=max_tokens or CONFIG.llm.max_tokens,
                **extra,
            )
            text = resp.choices[0].message.content or ""
            if json_mode:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("JSON parse failed, returning raw text: %s", text[:200])
                    return text
            return text
        except Exception as e:
            return self._handle_error(e)

    def plan_task(
        self,
        user_command: str,
        screen_summary: str,
        memory_context: str = "",
    ) -> dict[str, Any]:
        """Generate a task plan using the same Supervisor prompt as DeepSeek.

        The prompt structure is identical to the cloud client, but the
        request is routed to a smaller local model (default ``qwen2.5:7b``)
        suitable for lightweight verification / planning on the edge node.
        """
        system_prompt = self._build_supervisor_system_prompt()
        messages = [
            {"role": "user",
             "content": self._build_supervisor_user_prompt(
                 user_command, screen_summary, memory_context
             )}
        ]
        result = self.chat_completion(messages, system_prompt=system_prompt, json_mode=True)
        return result if isinstance(result, dict) else {"error": "invalid response"}

    def steer(self, current_context: str, new_instruction: str) -> str:
        """Handle /steer mid-execution guidance via the local model."""
        messages = [
            {"role": "user",
             "content": f"Current context:\n{current_context}\n\nNew instruction: {new_instruction}"}
        ]
        return self.chat_completion(messages, max_tokens=512)

    def consolidate_memory(self, episodes: list[dict]) -> list[dict]:
        """Extract patterns from episode history for semantic memory."""
        system_prompt = (
            "You are a memory consolidator. Analyse the given execution "
            "episodes and extract useful patterns, rules, or preferences.\n"
            "Return a JSON array of extracted patterns. Each pattern should "
            "have: category, key, value, description."
        )
        episodes_text = "\n".join(
            f"Episode {i+1}: {json.dumps(ep, default=str)}"
            for i, ep in enumerate(episodes[-10:])
        )
        messages = [
            {"role": "user",
             "content": f"Analyse these episodes and extract patterns:\n{episodes_text}"}
        ]
        result = self.chat_completion(
            messages, system_prompt=system_prompt, json_mode=True, max_tokens=1024
        )
        if isinstance(result, dict) and "patterns" in result:
            return result["patterns"]
        if isinstance(result, list):
            return result
        return []

    # ------------------------------------------------------------------
    # Error handling
    # ------------------------------------------------------------------
    def _handle_error(self, e: Exception) -> dict[str, Any]:
        """Translate exceptions into a graceful error dict.

        Connection/timeout errors (e.g. Ollama not running) get a friendly,
        actionable message rather than a raw stack trace.
        """
        if _CONN_ERRORS and isinstance(e, _CONN_ERRORS):
            logger.warning("Ollama server not reachable at %s: %s", self.base_url, e)
            return {
                "error": (
                    f"Ollama server not reachable at {self.base_url}. "
                    "Is 'ollama serve' running?"
                )
            }
        logger.exception("Ollama chat_completion failed")
        return {"error": str(e)}

    # ------------------------------------------------------------------
    # Supervisor prompts (mirrors DeepSeekClient for parity)
    # ------------------------------------------------------------------
    def _build_supervisor_system_prompt(self) -> str:
        return """You are a task supervisor for a desktop automation agent. Your job is to break down user commands into a structured execution plan.

Rules:
1. Return ONLY valid JSON matching the schema below.
2. Each task must specify a worker: "app" (launch/close apps), "input" (keyboard/mouse), "uia" (UI controls), or "browser" (web).
3. Be specific with parameters.
4. If the command is ambiguous, set needs_clarification to true.

Output schema:
{
  "intent": "short description of user intent",
  "reasoning": "brief explanation of your plan",
  "plan": [
    {"task_id": 1, "worker": "app", "action": "launch", "params": {"app": "notepad"}, "description": "启动记事本"},
    {"task_id": 2, "worker": "input", "action": "type_text", "params": {"text": "hello"}, "description": "输入文本 hello"}
  ],
  "confidence": 0.95,
  "needs_clarification": false,
  "clarification_question": ""
}"""

    def _build_supervisor_user_prompt(self, command: str, screen: str, memory: str) -> str:
        parts = [f"用户指令: {command}"]
        if screen:
            parts.append(f"\n当前屏幕状态:\n{screen}")
        if memory:
            parts.append(f"\n历史记忆:\n{memory}")
        return "\n".join(parts)
