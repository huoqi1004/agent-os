"""Semantic Memory: learned patterns, rules, and user preferences."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.memory.store import MemoryStore

logger = logging.getLogger(__name__)


class SemanticMemory:
    """Stores learned patterns and rules with vector search support.

    Categories:
    - app_pattern: how apps behave (window titles, class names)
    - ui_pattern: UI control conventions
    - user_preference: user habits and preferences
    """

    def __init__(self, store: "MemoryStore") -> None:
        self._store = store
        self._encoder = None
        self._encoder_loading = False
        self._encoder_lock = threading.Lock()

    def preload_encoder(self) -> None:
        """Pre-load the sentence-transformers model in a background thread.

        This prevents blocking the async event loop when search() is first called.
        Safe to call at startup; if it fails, search falls back to keyword mode.
        """
        if self._encoder is not None or self._encoder_loading:
            return
        self._encoder_loading = True
        thread = threading.Thread(target=self._load_encoder_sync, daemon=True)
        thread.start()

    def _load_encoder_sync(self) -> None:
        """Load the model synchronously (runs in background thread)."""
        with self._encoder_lock:
            if self._encoder is not None:
                return
            try:
                from sentence_transformers import SentenceTransformer
                self._encoder = SentenceTransformer("all-MiniLM-L6-v2")
                logger.info("Loaded sentence-transformers model: all-MiniLM-L6-v2")
            except ImportError:
                logger.warning("sentence-transformers not installed; vector search disabled.")
            except Exception:
                logger.exception("Failed to load sentence-transformers model")
            finally:
                self._encoder_loading = False

    def _get_encoder(self):
        """Return encoder if already loaded, else None (does NOT block)."""
        return self._encoder

    async def add(
        self,
        category: str,
        key: str,
        value: dict,
        description: str = "",
    ) -> str:
        """Add a semantic memory entry."""
        entry_id = uuid.uuid4().hex[:12]
        embedding = None

        # Generate embedding (non-blocking)
        encoder = self._get_encoder()
        if encoder:
            text = f"{category} {key} {description}"
            emb = await asyncio.to_thread(encoder.encode, text)
            embedding = emb.tolist()

        entry = {
            "entry_id": entry_id,
            "category": category,
            "key": key,
            "value": value,
            "embedding": embedding,
            "frequency": 1,
            "last_accessed": time.time(),
            "created_at": time.time(),
        }
        self._store.insert_semantic(entry)
        return entry_id

    async def search(self, query: str, top_k: int = 5) -> list[dict]:
        """Search semantic memory. Uses vector search if available, else keyword."""
        # Check if encoder is ready (non-blocking check)
        encoder = self._get_encoder()
        if encoder:
            # Run encoding in thread to avoid blocking event loop
            query_vec = await asyncio.to_thread(encoder.encode, query)
            query_vec = query_vec.tolist()
            results = self._store.search_semantics_vector(query_vec, limit=top_k)
            if results:
                return results

        # Fallback: keyword search
        return self._store.search_semantics_keyword(query, limit=top_k)

    def count(self) -> int:
        """Return total semantic memory count."""
        return self._store.count_semantics()

    async def get_by_category(self, category: str, limit: int = 20) -> list[dict]:
        """Get all entries in a category."""
        return self._store.query_semantics(category=category, limit=limit)
