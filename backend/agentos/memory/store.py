"""SQLite storage engine for Hermes memory system."""

from __future__ import annotations

import json
import logging
import sqlite3
import struct
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class MemoryStore:
    """SQLite-based persistent storage for episodic and semantic memory."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init_db(self) -> None:
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS episodes (
                id TEXT PRIMARY KEY,
                timestamp TEXT,
                user_command TEXT,
                task_id INTEGER,
                worker_name TEXT,
                action TEXT,
                params TEXT,
                result TEXT,
                success INTEGER,
                screenshot_path TEXT,
                duration_ms INTEGER
            );

            CREATE TABLE IF NOT EXISTS semantics (
                id TEXT PRIMARY KEY,
                category TEXT,
                key TEXT,
                value TEXT,
                embedding BLOB,
                frequency INTEGER DEFAULT 1,
                last_accessed TEXT,
                created_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_episodes_cmd ON episodes(user_command);
            CREATE INDEX IF NOT EXISTS idx_episodes_ts ON episodes(timestamp);
            CREATE INDEX IF NOT EXISTS idx_semantics_cat ON semantics(category);
            CREATE INDEX IF NOT EXISTS idx_semantics_key ON semantics(key);

            CREATE TABLE IF NOT EXISTS task_states (
                id TEXT PRIMARY KEY,
                user_command TEXT,
                state TEXT,
                plan_json TEXT,
                current_step INTEGER,
                total_steps INTEGER,
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS failure_patterns (
                id TEXT PRIMARY KEY,
                worker_name TEXT,
                action TEXT,
                app_name TEXT,
                error TEXT,
                pattern TEXT,
                suggested_params TEXT,
                occurrence_count INTEGER DEFAULT 1,
                created_at TEXT,
                last_seen TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_failures_worker ON failure_patterns(worker_name);
            CREATE INDEX IF NOT EXISTS idx_failures_action ON failure_patterns(action);

            CREATE TABLE IF NOT EXISTS execution_traces (
                span_id TEXT PRIMARY KEY,
                trace_id TEXT,
                parent_id TEXT,
                name TEXT,
                agent TEXT,
                start_time REAL,
                end_time REAL,
                duration_ms INTEGER,
                status TEXT,
                attributes TEXT,
                error TEXT
            );

            CREATE TABLE IF NOT EXISTS trace_events (
                event_id TEXT PRIMARY KEY,
                trace_id TEXT,
                span_id TEXT,
                timestamp REAL,
                agent TEXT,
                event_type TEXT,
                message TEXT,
                data TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_traces_trace ON execution_traces(trace_id);
            CREATE INDEX IF NOT EXISTS idx_traces_parent ON execution_traces(parent_id);
            CREATE INDEX IF NOT EXISTS idx_events_trace ON trace_events(trace_id);
            CREATE INDEX IF NOT EXISTS idx_events_span ON trace_events(span_id);
        """)
        conn.commit()

    # ── Episodic operations ──────────────────────────────────────

    def insert_episode(self, episode: dict) -> None:
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO episodes
            (id, timestamp, user_command, task_id, worker_name, action, params, result, success, screenshot_path, duration_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            episode.get("episode_id", ""),
            episode.get("timestamp", ""),
            episode.get("user_command", ""),
            episode.get("task_id", 0),
            episode.get("worker_name", ""),
            episode.get("action", ""),
            json.dumps(episode.get("params", {}), default=str),
            json.dumps(episode.get("result", {}), default=str),
            1 if episode.get("success") else 0,
            episode.get("screenshot_path", ""),
            episode.get("duration_ms", 0),
        ))
        conn.commit()

    def query_episodes(self, limit: int = 10, user_command: str = "") -> list[dict]:
        conn = self._get_conn()
        if user_command:
            rows = conn.execute(
                "SELECT * FROM episodes WHERE user_command LIKE ? ORDER BY timestamp DESC LIMIT ?",
                (f"%{user_command}%", limit)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM episodes ORDER BY timestamp DESC LIMIT ?",
                (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def count_episodes(self) -> int:
        conn = self._get_conn()
        row = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()
        return row[0] if row else 0

    # ── Semantic operations ─────────────────────────────────────

    def insert_semantic(self, entry: dict) -> None:
        conn = self._get_conn()
        embedding = entry.get("embedding")
        emb_blob = self._encode_embedding(embedding) if embedding else None
        conn.execute("""
            INSERT OR REPLACE INTO semantics
            (id, category, key, value, embedding, frequency, last_accessed, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            entry.get("entry_id", ""),
            entry.get("category", ""),
            entry.get("key", ""),
            json.dumps(entry.get("value", {}), default=str),
            emb_blob,
            entry.get("frequency", 1),
            entry.get("last_accessed", ""),
            entry.get("created_at", ""),
        ))
        conn.commit()

    def query_semantics(self, category: str = "", limit: int = 10) -> list[dict]:
        conn = self._get_conn()
        if category:
            rows = conn.execute(
                "SELECT * FROM semantics WHERE category = ? ORDER BY frequency DESC LIMIT ?",
                (category, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM semantics ORDER BY frequency DESC LIMIT ?",
                (limit,)
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["value"] = json.loads(d.get("value", "{}"))
            d["embedding"] = self._decode_embedding(d.get("embedding"))
            results.append(d)
        return results

    def search_semantics_keyword(self, keyword: str, limit: int = 5) -> list[dict]:
        """Keyword-based search on semantic memory."""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT * FROM semantics WHERE key LIKE ? OR value LIKE ? ORDER BY frequency DESC LIMIT ?",
            (f"%{keyword}%", f"%{keyword}%", limit)
        ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["value"] = json.loads(d.get("value", "{}"))
            results.append(d)
        return results

    def search_semantics_vector(self, query_vec: list[float], limit: int = 5) -> list[dict]:
        """Simple cosine similarity search on embeddings."""
        conn = self._get_conn()
        rows = conn.execute("SELECT * FROM semantics WHERE embedding IS NOT NULL").fetchall()
        scored = []
        for r in rows:
            d = dict(r)
            emb = self._decode_embedding(d.get("embedding"))
            if emb:
                sim = self._cosine_sim(query_vec, emb)
                scored.append((sim, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for sim, d in scored[:limit]:
            d["similarity"] = sim
            d["value"] = json.loads(d.get("value", "{}"))
            results.append(d)
        return results

    def count_semantics(self) -> int:
        conn = self._get_conn()
        row = conn.execute("SELECT COUNT(*) FROM semantics").fetchone()
        return row[0] if row else 0

    def clear_all(self) -> None:
        conn = self._get_conn()
        conn.execute("DELETE FROM episodes")
        conn.execute("DELETE FROM semantics")
        conn.execute("DELETE FROM task_states")
        conn.execute("DELETE FROM failure_patterns")
        conn.execute("DELETE FROM execution_traces")
        conn.execute("DELETE FROM trace_events")
        conn.commit()

    # ── Task state persistence (Phase 1: crash recovery) ──────────────────

    def save_task_state(self, state_id: str, user_command: str, state: str,
                        plan_json: str, current_step: int, total_steps: int) -> None:
        """Persist current task state for crash recovery."""
        conn = self._get_conn()
        import time as _time
        now = _time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.execute("""
            INSERT OR REPLACE INTO task_states
            (id, user_command, state, plan_json, current_step, total_steps, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM task_states WHERE id=?), ?), ?)
        """, (state_id, user_command, state, plan_json, current_step, total_steps,
              state_id, now, now))
        conn.commit()

    def load_task_state(self, state_id: str) -> dict | None:
        """Load a persisted task state."""
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM task_states WHERE id = ?", (state_id,)).fetchone()
        return dict(row) if row else None

    def get_pending_tasks(self) -> list[dict]:
        """Get all incomplete tasks (for crash recovery)."""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT * FROM task_states WHERE state IN ('planning', 'executing', 'paused') ORDER BY updated_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_task_state(self, state_id: str) -> None:
        """Delete a completed task state."""
        conn = self._get_conn()
        conn.execute("DELETE FROM task_states WHERE id = ?", (state_id,))
        conn.commit()

    # ── Failure patterns (Phase 1: learning from failures) ────────────────

    def insert_failure_pattern(self, pattern: dict) -> None:
        """Insert or update a failure pattern."""
        conn = self._get_conn()
        import time as _time
        now = _time.strftime("%Y-%m-%dT%H:%M:%S")
        # Check if similar pattern exists
        existing = conn.execute(
            "SELECT id, occurrence_count FROM failure_patterns WHERE worker_name=? AND action=? AND error LIKE ?",
            (pattern.get("worker_name", ""), pattern.get("action", ""),
             f"%{pattern.get('error', '')[:50]}%")
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE failure_patterns SET occurrence_count = ?, last_seen = ?, suggested_params = ? WHERE id = ?",
                (existing["occurrence_count"] + 1, now, pattern.get("suggested_params", ""), existing["id"])
            )
        else:
            conn.execute("""
                INSERT INTO failure_patterns
                (id, worker_name, action, app_name, error, pattern, suggested_params, occurrence_count, created_at, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """, (
                pattern.get("id", ""),
                pattern.get("worker_name", ""),
                pattern.get("action", ""),
                pattern.get("app_name", ""),
                pattern.get("error", ""),
                pattern.get("pattern", ""),
                pattern.get("suggested_params", ""),
                now, now,
            ))
        conn.commit()

    def get_failure_patterns(self, worker_name: str = "", action: str = "",
                             limit: int = 10) -> list[dict]:
        """Get failure patterns, optionally filtered."""
        conn = self._get_conn()
        query = "SELECT * FROM failure_patterns"
        params = []
        conditions = []
        if worker_name:
            conditions.append("worker_name = ?")
            params.append(worker_name)
        if action:
            conditions.append("action = ?")
            params.append(action)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY occurrence_count DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def db_size(self) -> int:
        """Return database file size in bytes."""
        try:
            return self.db_path.stat().st_size
        except Exception:
            return 0

    # ── Helpers ─────────────────────────────────────────────────

    @staticmethod
    def _encode_embedding(vec: list[float]) -> bytes:
        """Encode float list to bytes for BLOB storage."""
        return struct.pack(f'{len(vec)}f', *vec)

    @staticmethod
    def _decode_embedding(blob: bytes | None) -> list[float] | None:
        """Decode BLOB to float list."""
        if not blob:
            return None
        n = len(blob) // 4
        return list(struct.unpack(f'{n}f', blob))

    @staticmethod
    def _cosine_sim(a: list[float], b: list[float]) -> float:
        """Compute cosine similarity between two vectors."""
        if len(a) != len(b) or not a:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        norm_a = sum(x * x for x in a) ** 0.5
        norm_b = sum(y * y for y in b) ** 0.5
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)
