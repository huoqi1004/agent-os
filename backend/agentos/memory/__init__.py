"""Memory package - Hermes-style persistent memory."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agentos.memory.store import MemoryStore
from agentos.memory.working import WorkingMemory
from agentos.memory.episodic import EpisodicMemory
from agentos.memory.semantic import SemanticMemory
from agentos.memory.consolidator import MemoryConsolidator

if TYPE_CHECKING:
    from agentos.config import AppConfig
    from agentos.llm.deepseek import DeepSeekClient

logger = logging.getLogger(__name__)


class MemoryManager:
    """Central memory manager - Hermes-style layered memory.

    Layers:
    - WorkingMemory: current task context (in-memory)
    - EpisodicMemory: execution traces (SQLite)
    - SemanticMemory: learned patterns (SQLite + vector search)
    - Consolidator: episodic -> semantic compression
    """

    def __init__(self, config: "AppConfig", llm: "DeepSeekClient | None" = None) -> None:
        self.store = MemoryStore(config.memory_db_path)
        self.working = WorkingMemory()
        self.episodic = EpisodicMemory(self.store)
        self.semantic = SemanticMemory(self.store)
        self.consolidator = MemoryConsolidator(self.episodic, self.semantic, llm)

    async def retrieve(self, user_command: str) -> str:
        """Retrieve relevant memories for a user command.
        Returns formatted context string for injection into Supervisor prompt.
        """
        parts = []

        # 1. Semantic memory: keyword + vector search
        semantic_results = await self.semantic.search(user_command, top_k=3)
        if semantic_results:
            parts.append("[相关记忆]")
            for entry in semantic_results:
                parts.append(f"- {entry.get('category', '')}: {entry.get('key', '')} = {entry.get('value', '')}")

        # 2. Recent episodic memories
        episodes = await self.episodic.get_recent(limit=3)
        if episodes:
            parts.append("\n[最近执行记录]")
            for ep in episodes:
                status = "✓" if ep.get("success") else "✗"
                parts.append(f"- {status} {ep.get('user_command', '')[:60]}")

        return "\n".join(parts) if parts else ""

    async def record_episode(self, **kwargs) -> None:
        """Record a single execution step to episodic memory."""
        await self.episodic.record(**kwargs)
        # Also update working memory
        self.working.add_step(kwargs)

    async def consolidate(self) -> None:
        """Run memory consolidation after task completion."""
        try:
            await self.consolidator.consolidate()
        except Exception:
            logger.exception("Memory consolidation failed")

    def get_stats(self) -> dict:
        """Return memory statistics."""
        return {
            "episodic_count": self.episodic.count(),
            "semantic_count": self.semantic.count(),
            "db_size": self.store.db_size(),
        }

    def clear_all(self) -> None:
        """Clear all persistent memory."""
        self.store.clear_all()
        self.working.clear()
