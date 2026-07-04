"""Custom sub-agent manager.

Allows users to create, configure, call, and delete custom sub-agents.
Each custom agent has its own system prompt, assigned workers, and
optional model overrides. Agents are persisted in SQLite.

Execution model: a custom agent receives user text, constructs a
contextual prompt using its system_prompt + available workers, calls the
LLM, and returns a structured plan or direct response.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# All workers available for assignment to custom agents
AVAILABLE_WORKERS = [
    "app", "input", "uia", "browser", "web",
    "finance", "content", "freelance", "knowledge",
]


@dataclass
class CustomAgent:
    """A user-defined sub-agent."""
    agent_id: str
    name: str
    description: str = ""
    system_prompt: str = ""
    assigned_workers: list[str] = field(default_factory=lambda: ["web"])
    model: str = ""  # empty = use default
    temperature: float = 0.3
    is_active: bool = True
    created_at: float = 0.0
    updated_at: float = 0.0
    call_count: int = 0

    def to_dict(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "description": self.description,
            "system_prompt": self.system_prompt,
            "assigned_workers": self.assigned_workers,
            "model": self.model,
            "temperature": self.temperature,
            "is_active": self.is_active,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "call_count": self.call_count,
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "CustomAgent":
        return cls(
            agent_id=row["agent_id"],
            name=row["name"],
            description=row["description"] or "",
            system_prompt=row["system_prompt"] or "",
            assigned_workers=json.loads(row["assigned_workers"] or "[]"),
            model=row["model"] or "",
            temperature=float(row["temperature"] or 0.3),
            is_active=bool(row["is_active"]),
            created_at=float(row["created_at"] or 0),
            updated_at=float(row["updated_at"] or 0),
            call_count=int(row["call_count"] or 0),
        )


class CustomAgentManager:
    """Manages user-defined sub-agents with SQLite persistence."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS custom_agents (
                    agent_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT DEFAULT '',
                    system_prompt TEXT DEFAULT '',
                    assigned_workers TEXT DEFAULT '[]',
                    model TEXT DEFAULT '',
                    temperature REAL DEFAULT 0.3,
                    is_active INTEGER DEFAULT 1,
                    created_at REAL,
                    updated_at REAL,
                    call_count INTEGER DEFAULT 0
                )
            """)

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        return conn

    # ── CRUD ──────────────────────────────────────────────────

    def create(self, name: str, description: str = "",
               system_prompt: str = "",
               assigned_workers: list[str] | None = None,
               model: str = "", temperature: float = 0.3) -> CustomAgent:
        """Create a new custom agent."""
        agent_id = uuid.uuid4().hex[:12]
        now = time.time()
        workers = assigned_workers or ["web"]
        # Validate workers
        workers = [w for w in workers if w in AVAILABLE_WORKERS]

        with self._get_conn() as conn:
            conn.execute("""
                INSERT INTO custom_agents
                    (agent_id, name, description, system_prompt,
                     assigned_workers, model, temperature, is_active,
                     created_at, updated_at, call_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 0)
            """, (agent_id, name, description, system_prompt,
                  json.dumps(workers), model, temperature, now, now))
            conn.commit()

        logger.info("Created custom agent: %s (%s)", name, agent_id)
        return self.get(agent_id)  # type: ignore

    def get(self, agent_id: str) -> CustomAgent | None:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM custom_agents WHERE agent_id = ?",
                (agent_id,)
            ).fetchone()
        return CustomAgent.from_row(row) if row else None

    def list_all(self) -> list[CustomAgent]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM custom_agents ORDER BY updated_at DESC"
            ).fetchall()
        return [CustomAgent.from_row(r) for r in rows]

    def list_active(self) -> list[CustomAgent]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM custom_agents WHERE is_active = 1 ORDER BY name"
            ).fetchall()
        return [CustomAgent.from_row(r) for r in rows]

    def update(self, agent_id: str, **kwargs: Any) -> CustomAgent | None:
        """Update agent fields. Returns updated agent or None."""
        agent = self.get(agent_id)
        if not agent:
            return None

        allowed = {"name", "description", "system_prompt",
                   "assigned_workers", "model", "temperature", "is_active"}
        updates: list[tuple[str, Any]] = []
        for key, value in kwargs.items():
            if key not in allowed:
                continue
            if key == "assigned_workers":
                value = json.dumps([w for w in value if w in AVAILABLE_WORKERS])
            elif key == "is_active":
                value = 1 if value else 0
            updates.append((key, value))

        if not updates:
            return agent

        updates.append(("updated_at", time.time()))
        set_clause = ", ".join(f"{k} = ?" for k, _ in updates)
        values = [v for _, v in updates]

        with self._get_conn() as conn:
            conn.execute(
                f"UPDATE custom_agents SET {set_clause} WHERE agent_id = ?",
                (*values, agent_id)
            )
            conn.commit()

        logger.info("Updated custom agent: %s", agent_id)
        return self.get(agent_id)

    def delete(self, agent_id: str) -> bool:
        with self._get_conn() as conn:
            cursor = conn.execute(
                "DELETE FROM custom_agents WHERE agent_id = ?",
                (agent_id,)
            )
            conn.commit()
            deleted = cursor.rowcount > 0
        if deleted:
            logger.info("Deleted custom agent: %s", agent_id)
        return deleted

    def increment_call_count(self, agent_id: str) -> None:
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE custom_agents SET call_count = call_count + 1 WHERE agent_id = ?",
                (agent_id,)
            )
            conn.commit()

    # ── Execution ─────────────────────────────────────────────

    async def execute(self, agent_id: str, user_input: str,
                      runtime: Any) -> dict:
        """Execute a custom agent with user input.

        Constructs a prompt using the agent's system_prompt and available
        workers, calls the LLM, and returns the response.
        """
        agent = self.get(agent_id)
        if not agent:
            return {"error": "Agent not found"}
        if not agent.is_active:
            return {"error": "Agent is disabled"}

        self.increment_call_count(agent_id)

        # Build the system prompt
        sys_prompt = agent.system_prompt or self._default_prompt(agent)

        # Add available workers info
        workers_info = self._build_workers_info(agent.assigned_workers, runtime)
        full_prompt = f"{sys_prompt}\n\n{workers_info}"

        # Add available skills info
        skills_info = self._build_skills_info(runtime)
        if skills_info:
            full_prompt += f"\n\n{skills_info}"

        # Call LLM
        messages = [
            {"role": "system", "content": full_prompt},
            {"role": "user", "content": user_input},
        ]

        # Add conversation history if available
        if hasattr(runtime, "get_conversation_history"):
            history = runtime.get_conversation_history()
            if history:
                messages = [
                    {"role": "system", "content": full_prompt},
                ] + history[-10:] + [
                    {"role": "user", "content": user_input},
                ]

        try:
            model = agent.model or None
            result = runtime.llm.chat_completion(
                messages=messages,
                system_prompt="",
                temperature=agent.temperature,
                max_tokens=4096,
                model=model,
            )
            return {
                "agent_id": agent_id,
                "agent_name": agent.name,
                "response": result if isinstance(result, str) else str(result),
                "status": "ok",
            }
        except Exception as e:
            logger.error("Custom agent execution failed: %s", e)
            return {"error": str(e), "status": "error"}

    def _default_prompt(self, agent: CustomAgent) -> str:
        """Generate a default system prompt based on agent config."""
        return (
            f"You are '{agent.name}', a specialized AI assistant.\n"
            f"Description: {agent.description}\n"
            f"You have access to the following tools: {', '.join(agent.assigned_workers)}.\n"
            f"Help the user accomplish their task by providing clear instructions "
            f"or generating structured plans that use your available tools.\n"
            f"Respond in a helpful, concise manner."
        )

    def _build_workers_info(self, workers: list[str], runtime: Any) -> str:
        """Build a description of available workers and their actions."""
        lines = ["## Available Workers and Actions:"]
        for worker_name in workers:
            worker = runtime.workers.get(worker_name)
            if worker:
                caps = getattr(worker, "capabilities", []) or []
                lines.append(f"- **{worker_name}**: {', '.join(caps)}")
        return "\n".join(lines)

    def _build_skills_info(self, runtime: Any) -> str:
        """Build a description of available skills."""
        if not hasattr(runtime, "skill_registry"):
            return ""
        skills = runtime.skill_registry.get_active()
        if not skills:
            return ""
        lines = ["## Available Skills (use via Skill tool):"]
        for skill in skills:
            lines.append(f"- **{skill.name}**: {skill.description}")
        return "\n".join(lines)

    # ── Registry for LLM system prompt ────────────────────────

    def to_prompt_section(self) -> str:
        """Generate a section for the LLM system prompt listing custom agents."""
        agents = self.list_active()
        if not agents:
            return ""
        lines = ["\n## Custom Sub-Agents (can be invoked for specialized tasks):"]
        for a in agents:
            lines.append(
                f"- **{a.name}** (id: {a.agent_id}): {a.description} "
                f"[workers: {', '.join(a.assigned_workers)}]"
            )
        lines.append(
            "\nWhen a user request matches a custom agent's specialty, "
            "include a step with worker='custom' and action='delegate' "
            "with params {'agent_id': '<id>', 'input': '<user request>'}."
        )
        return "\n".join(lines)
