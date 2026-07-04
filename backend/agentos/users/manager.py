"""User Manager: multi-user session management and isolation.

Phase 4 (v2.0): Supports multiple users with separate sessions,
memory spaces, and configurations. Uses token-based authentication
for WebSocket and REST access.

User lifecycle:
1. Register: create account (username + password hash)
2. Login: verify credentials, create session token
3. Use: all operations scoped to user_id
4. Logout: invalidate session token

Memory isolation:
- Each user has their own episodic/semantic memory namespace
- Working memory is per-session
- Skills are shared (global), but preferences are per-user
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Password hashing parameters (PBKDF2-HMAC-SHA256).
_PBKDF2_ALGO = "sha256"
_PBKDF2_ITERATIONS = 200_000
_PBKDF2_PREFIX = "pbkdf2_sha256"


@dataclass
class UserSession:
    """An active user session."""

    token: str = ""
    user_id: str = ""
    username: str = ""
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    permissions: list[str] = field(default_factory=lambda: ["read", "write", "execute"])

    @property
    def is_valid(self) -> bool:
        return bool(self.token) and (self.expires_at == 0 or time.time() < self.expires_at)

    def to_dict(self) -> dict:
        return {
            "token": self.token,
            "user_id": self.user_id,
            "username": self.username,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "permissions": self.permissions,
        }


class UserManager:
    """Manages user accounts, sessions, and per-user data isolation.

    Uses SQLite for persistence. Passwords are hashed with salt.
    Session tokens are cryptographically random.
    """

    SESSION_TIMEOUT = 86400 * 7  # 7 days

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._sessions: dict[str, UserSession] = {}  # token → session
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init_db(self) -> None:
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                display_name TEXT DEFAULT '',
                role TEXT DEFAULT 'user',
                created_at TEXT,
                last_login TEXT
            );

            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id TEXT,
                key TEXT,
                value TEXT,
                PRIMARY KEY (user_id, key)
            );

            CREATE TABLE IF NOT EXISTS user_memory_scope (
                user_id TEXT,
                episode_id TEXT,
                PRIMARY KEY (user_id, episode_id)
            );

            CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
        """)
        conn.commit()

    # ── User Account Management ───────────────────────────────

    def register(self, username: str, password: str,
                 display_name: str = "") -> dict[str, Any]:
        """Register a new user account."""
        conn = self._get_conn()

        # Check if username exists
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing:
            return {"status": "error", "error": "Username already exists"}

        # Hash password with salt
        salt = secrets.token_hex(16)
        password_hash = self._hash_password(password, salt)
        user_id = secrets.token_hex(12)
        now = time.strftime("%Y-%m-%dT%H:%M:%S")

        conn.execute("""
            INSERT INTO users (id, username, password_hash, salt, display_name, role, created_at)
            VALUES (?, ?, ?, ?, ?, 'user', ?)
        """, (user_id, username, password_hash, salt, display_name or username, now))
        conn.commit()

        logger.info("User registered: %s (id=%s)", username, user_id)
        return {"status": "created", "user_id": user_id, "username": username}

    def login(self, username: str, password: str) -> dict[str, Any]:
        """Login and create a session token."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()

        if not row:
            return {"status": "error", "error": "User not found"}

        if not self._verify_password(password, row["salt"], row["password_hash"]):
            return {"status": "error", "error": "Invalid password"}

        # Transparently upgrade legacy (unsalted SHA-256) hashes on login.
        if not str(row["password_hash"]).startswith(_PBKDF2_PREFIX + "$"):
            new_salt = secrets.token_hex(16)
            new_hash = self._hash_password(password, new_salt)
            conn.execute(
                "UPDATE users SET password_hash = ?, salt = ? WHERE id = ?",
                (new_hash, new_salt, row["id"]),
            )

        # Create session
        token = secrets.token_hex(24)
        session = UserSession(
            token=token,
            user_id=row["id"],
            username=row["username"],
            created_at=time.time(),
            expires_at=time.time() + self.SESSION_TIMEOUT,
        )
        self._sessions[token] = session

        # Update last login
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.execute(
            "UPDATE users SET last_login = ? WHERE id = ?", (now, row["id"])
        )
        conn.commit()

        logger.info("User logged in: %s", username)
        return {
            "status": "ok",
            "token": token,
            "user_id": row["id"],
            "username": row["username"],
            "display_name": row["display_name"],
            "expires_at": session.expires_at,
        }

    def logout(self, token: str) -> dict:
        """Logout by invalidating the session token."""
        if token in self._sessions:
            session = self._sessions.pop(token)
            logger.info("User logged out: %s", session.username)
            return {"status": "ok"}
        return {"status": "not_found"}

    def get_session(self, token: str) -> UserSession | None:
        """Get a session by token, checking expiry."""
        session = self._sessions.get(token)
        if session and session.is_valid:
            return session
        elif session:
            # Expired
            self._sessions.pop(token, None)
        return None

    def verify_token(self, token: str) -> bool:
        """Verify a user session token."""
        return self.get_session(token) is not None

    # ── User Preferences ──────────────────────────────────────

    def get_preference(self, user_id: str, key: str, default: str = "") -> str:
        """Get a user preference value."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT value FROM user_preferences WHERE user_id = ? AND key = ?",
            (user_id, key)
        ).fetchone()
        return row["value"] if row else default

    def set_preference(self, user_id: str, key: str, value: str) -> None:
        """Set a user preference value."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO user_preferences (user_id, key, value)
            VALUES (?, ?, ?)
        """, (user_id, key, value))
        conn.commit()

    def get_all_preferences(self, user_id: str) -> dict[str, str]:
        """Get all preferences for a user."""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT key, value FROM user_preferences WHERE user_id = ?", (user_id,)
        ).fetchall()
        return {row["key"]: row["value"] for row in rows}

    # ── User Listing (admin) ──────────────────────────────────

    def list_users(self) -> list[dict]:
        """List all registered users (admin function)."""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT id, username, display_name, role, created_at, last_login FROM users"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_user_count(self) -> int:
        conn = self._get_conn()
        row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
        return row[0] if row else 0

    def get_active_session_count(self) -> int:
        return len(self._sessions)

    # ── Helpers ────────────────────────────────────────────────

    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        """Hash a password with salt using PBKDF2-HMAC-SHA256.

        Returns a self-describing string so the algorithm/iterations can be
        upgraded over time: ``pbkdf2_sha256$<iterations>$<hex_hash>``.
        """
        dk = hashlib.pbkdf2_hmac(
            _PBKDF2_ALGO, password.encode("utf-8"), salt.encode("utf-8"),
            _PBKDF2_ITERATIONS,
        )
        return f"{_PBKDF2_PREFIX}${_PBKDF2_ITERATIONS}${dk.hex()}"

    @classmethod
    def _verify_password(cls, password: str, salt: str, stored: str) -> bool:
        """Verify a password against a stored hash in constant time.

        Supports both the current PBKDF2 format and the legacy unsalted
        SHA-256 format (``sha256(salt:password)``) for backward compatibility.
        """
        stored = stored or ""
        if stored.startswith(_PBKDF2_PREFIX + "$"):
            try:
                _, iters_s, _ = stored.split("$", 2)
                iterations = int(iters_s)
            except (ValueError, TypeError):
                return False
            dk = hashlib.pbkdf2_hmac(
                _PBKDF2_ALGO, password.encode("utf-8"), salt.encode("utf-8"),
                iterations,
            )
            candidate = f"{_PBKDF2_PREFIX}${iterations}${dk.hex()}"
            return hmac.compare_digest(candidate, stored)

        # Legacy fallback: original unsalted-round SHA-256 scheme.
        legacy = hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()
        return hmac.compare_digest(legacy, stored)

    def get_stats(self) -> dict:
        return {
            "total_users": self.get_user_count(),
            "active_sessions": self.get_active_session_count(),
        }
