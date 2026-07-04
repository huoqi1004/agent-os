"""Episodic Memory: persistent execution traces."""

from __future__ import annotations

import logging
import time
import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.memory.store import MemoryStore

logger = logging.getLogger(__name__)


class EpisodicMemory:
    """Stores execution episode traces in SQLite.

    Each episode records a single task step: who, what, when, result.
    """

    def __init__(self, store: "MemoryStore") -> None:
        self._store = store

    async def record(
        self,
        user_command: str = "",
        task_id: int = 0,
        worker_name: str = "",
        action: str = "",
        params: dict | None = None,
        result: dict | None = None,
        success: bool = False,
        screenshot_path: str = "",
        duration_ms: int = 0,
    ) -> str:
        """Record a single execution episode."""
        episode_id = uuid.uuid4().hex[:12]
        episode = {
            "episode_id": episode_id,
            "timestamp": time.time(),
            "user_command": user_command,
            "task_id": task_id,
            "worker_name": worker_name,
            "action": action,
            "params": params or {},
            "result": result or {},
            "success": success,
            "screenshot_path": screenshot_path,
            "duration_ms": duration_ms,
        }
        self._store.insert_episode(episode)
        logger.debug("Recorded episode %s: %s.%s", episode_id, worker_name, action)
        return episode_id

    async def get_recent(self, limit: int = 10) -> list[dict]:
        """Get recent episodes."""
        return self._store.query_episodes(limit=limit)

    async def get_by_command(self, command: str, limit: int = 5) -> list[dict]:
        """Get episodes matching a user command."""
        return self._store.query_episodes(limit=limit, user_command=command)

    async def get_all(self, limit: int = 100) -> list[dict]:
        """Get all episodes (up to limit)."""
        return self._store.query_episodes(limit=limit)

    def count(self) -> int:
        """Return total episode count."""
        return self._store.count_episodes()
