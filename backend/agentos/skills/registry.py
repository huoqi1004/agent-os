"""Skill Registry: discover, register, and manage Skills."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from agentos.core.models import SkillConfig
from agentos.skills.loader import SkillLoader

logger = logging.getLogger(__name__)


class SkillRegistry:
    """Manages skill discovery, registration, and lifecycle.

    Scans skills/ directory for SKILL.md files (agentskills.io standard).
    Supports hot-reload via refresh().
    """

    def __init__(self, skills_dir: Path) -> None:
        self._skills_dir = Path(skills_dir)
        self._skills: dict[str, SkillConfig] = {}
        self._disabled: set[str] = set()

    def scan(self) -> list[SkillConfig]:
        """Scan skills directory and register all found skills."""
        self._skills.clear()
        results: list[SkillConfig] = []

        if not self._skills_dir.exists():
            logger.info("Skills dir does not exist: %s", self._skills_dir)
            return results

        for entry in self._skills_dir.iterdir():
            if not entry.is_dir():
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.exists():
                continue
            config = SkillLoader.load_skill(entry)
            if config and config.name:
                if config.name in self._disabled:
                    config.is_active = False
                self._skills[config.name] = config
                results.append(config)
                logger.info("Registered skill: %s", config.name)

        return results

    def refresh(self) -> list[SkillConfig]:
        """Re-scan skills directory (hot-reload)."""
        return self.scan()

    def get(self, name: str) -> SkillConfig | None:
        """Get a skill by name."""
        return self._skills.get(name)

    def get_all(self) -> list[SkillConfig]:
        """Get all registered skills."""
        return list(self._skills.values())

    def get_active(self) -> list[SkillConfig]:
        """Get all active skills."""
        return [s for s in self._skills.values() if s.is_active]

    def enable(self, name: str) -> bool:
        """Enable a skill."""
        skill = self._skills.get(name)
        if skill:
            skill.is_active = True
            self._disabled.discard(name)
            return True
        return False

    def disable(self, name: str) -> bool:
        """Disable a skill."""
        skill = self._skills.get(name)
        if skill:
            skill.is_active = False
            self._disabled.add(name)
            return True
        return False

    def get_skill_body(self, name: str) -> str:
        """Load the prompt body for a skill (progressive disclosure)."""
        skill = self._skills.get(name)
        if not skill:
            return f"Error: Skill '{name}' not found."
        return SkillLoader.load_skill_body(Path(skill.folder_path))

    def count(self) -> int:
        return len(self._skills)

    def to_tool_description(self) -> str:
        """Generate the unified Skill tool description listing all active skills."""
        active = self.get_active()
        if not active:
            return "No skills available."

        lines = [
            "Execute a skill within the main conversation.",
            "When users ask you to perform tasks, check if any of the available skills below can help.",
            "",
            "Available skills:",
        ]
        for s in active:
            lines.append(f"- name: {s.name} - {s.description}")
        lines.append("")
        lines.append("Invoke a skill by passing its name.")
        return "\n".join(lines)
