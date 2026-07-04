"""Memory Consolidator: episodic → semantic compression."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.memory.episodic import EpisodicMemory
    from agentos.memory.semantic import SemanticMemory
    from agentos.llm.deepseek import DeepSeekClient

logger = logging.getLogger(__name__)


class MemoryConsolidator:
    """Consolidates episodic memories into semantic patterns.

    Runs after each task completion to extract reusable knowledge:
    - App behavior patterns (window titles, class names)
    - UI conventions
    - User preferences
    """

    def __init__(
        self,
        episodic: "EpisodicMemory",
        semantic: "SemanticMemory",
        llm: "DeepSeekClient | None" = None,
    ) -> None:
        self._episodic = episodic
        self._semantic = semantic
        self._llm = llm

    async def consolidate(self) -> int:
        """Run consolidation. Returns number of patterns extracted."""
        # Get recent episodes
        episodes = await self._episodic.get_recent(limit=20)
        if not episodes:
            return 0

        # Group by user command
        commands: dict[str, list[dict]] = {}
        for ep in episodes:
            cmd = ep.get("user_command", "")
            if cmd:
                commands.setdefault(cmd, []).append(ep)

        patterns_extracted = 0

        # Method 1: Rule-based pattern extraction (fast, no LLM)
        for cmd, eps in commands.items():
            count = len(eps)
            if count >= 1:
                # Extract app patterns
                for ep in eps:
                    worker = ep.get("worker_name", "")
                    action = ep.get("action", "")
                    success = ep.get("success", False)
                    params = ep.get("params", {})

                    # params may be stored as JSON string in SQLite
                    if isinstance(params, str):
                        try:
                            params = json.loads(params) if params else {}
                        except (json.JSONDecodeError, TypeError):
                            params = {}

                    # Pattern: app launch success
                    if worker == "app" and action == "launch" and success:
                        app_name = params.get("app", "") if isinstance(params, dict) else ""
                        if app_name:
                            await self._semantic.add(
                                category="app_pattern",
                                key=f"launch_{app_name}",
                                value={"app": app_name, "success": True},
                                description=f"应用 {app_name} 启动成功",
                            )
                            patterns_extracted += 1

        # Method 2: LLM-based pattern extraction (deeper, slower)
        if self._llm and episodes:
            try:
                episodes_data = []
                for ep in episodes[-10:]:
                    ep_params = ep.get("params", {})
                    if isinstance(ep_params, str):
                        try:
                            ep_params = json.loads(ep_params) if ep_params else {}
                        except (json.JSONDecodeError, TypeError):
                            ep_params = {}
                    episodes_data.append({
                        "worker": ep.get("worker_name", ""),
                        "action": ep.get("action", ""),
                        "success": ep.get("success", False),
                        "params": ep_params,
                    })
                patterns = await asyncio.to_thread(self._llm.consolidate_memory, episodes_data)
                for p in patterns if isinstance(patterns, list) else []:
                    category = p.get("category", "general")
                    key = p.get("key", "")
                    value = p.get("value", {})
                    desc = p.get("description", "")
                    if key:
                        await self._semantic.add(
                            category=category, key=key, value=value, description=desc,
                        )
                        patterns_extracted += 1
            except Exception:
                logger.exception("LLM-based consolidation failed")

        logger.info("Consolidated %d patterns from %d episodes", patterns_extracted, len(episodes))
        return patterns_extracted
