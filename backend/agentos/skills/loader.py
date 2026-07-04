"""SKILL.md parser and loader (agentskills.io standard)."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from agentos.core.models import SkillConfig

logger = logging.getLogger(__name__)


class SkillLoader:
    """Parses SKILL.md files with YAML frontmatter + markdown body."""

    @staticmethod
    def parse_skill_md(content: str) -> tuple[dict[str, Any], str]:
        """Parse SKILL.md content into (frontmatter_dict, body_text).
        
        Format:
        ---
        name: skill-name
        description: ...
        ---
        Body text (prompt for the AI)
        """
        frontmatter: dict[str, Any] = {}
        body = content

        if content.startswith("---"):
            end_idx = content.find("---", 3)
            if end_idx > 0:
                yaml_text = content[3:end_idx].strip()
                body = content[end_idx + 3:].strip()
                frontmatter = SkillLoader._parse_yaml_simple(yaml_text)

        return frontmatter, body

    @staticmethod
    def _parse_yaml_simple(yaml_text: str) -> dict[str, Any]:
        """Simple YAML parser for flat key-value frontmatter.
        Does not handle nested structures or complex YAML.
        """
        result: dict[str, Any] = {}
        for line in yaml_text.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" in line:
                key, _, value = line.partition(":")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                result[key] = value
        return result

    @staticmethod
    def load_skill(skill_dir: Path) -> SkillConfig | None:
        """Load a skill from a directory containing SKILL.md."""
        skill_md_path = skill_dir / "SKILL.md"
        if not skill_md_path.exists():
            logger.warning("No SKILL.md found in %s", skill_dir)
            return None

        try:
            content = skill_md_path.read_text(encoding="utf-8")
            frontmatter, body = SkillLoader.parse_skill_md(content)

            name = frontmatter.get("name", skill_dir.name)
            description = frontmatter.get("description", "")

            if not name:
                logger.warning("SKILL.md in %s has no 'name' field", skill_dir)
                return None

            config = SkillConfig(
                name=name,
                description=description,
                license_=frontmatter.get("license", "MIT"),
                compatibility=frontmatter.get("compatibility", ""),
                allowed_tools=frontmatter.get("allowed-tools", ""),
                version=frontmatter.get("version", "1.0.0"),
                author=frontmatter.get("author", ""),
                folder_path=str(skill_dir),
                is_active=True,
                has_scripts=(skill_dir / "scripts").exists(),
                has_references=(skill_dir / "references").exists(),
                has_assets=(skill_dir / "assets").exists(),
            )
            return config
        except Exception:
            logger.exception("Failed to load skill from %s", skill_dir)
            return None

    @staticmethod
    def load_skill_body(skill_dir: Path) -> str:
        """Load just the body (prompt text) from a SKILL.md file."""
        skill_md_path = skill_dir / "SKILL.md"
        if not skill_md_path.exists():
            return ""
        content = skill_md_path.read_text(encoding="utf-8")
        _, body = SkillLoader.parse_skill_md(content)
        return body
