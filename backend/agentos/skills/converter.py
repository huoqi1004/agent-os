"""SkillToolConverter: unify all skills into a single 'Skill' tool (OpenDeepWiki-style)."""

from __future__ import annotations

import json
import logging
from typing import Any

from agentos.skills.registry import SkillRegistry

logger = logging.getLogger(__name__)


class SkillToolConverter:
    """Converts multiple skills into a single unified 'Skill' tool.

    Following OpenDeepWiki's approach:
    - All skills are merged into one tool named "Skill"
    - Tool description lists all available skills
    - When invoked, loads the skill's SKILL.md body and returns it as prompt
    - This implements Progressive Disclosure: list → load body → execute
    """

    def __init__(self, registry: SkillRegistry) -> None:
        self._registry = registry

    def build_tool_schema(self) -> dict[str, Any]:
        """Build OpenAI function-calling schema for the unified Skill tool."""
        return {
            "type": "function",
            "function": {
                "name": "Skill",
                "description": self._registry.to_tool_description(),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "The name of the skill to load (select from available skills listed in the description)",
                        }
                    },
                    "required": ["name"],
                },
            },
        }

    async def invoke(self, name: str) -> str:
        """Invoke a skill by name. Returns the skill's prompt body."""
        skill = self._registry.get(name)
        if not skill:
            active = [s.name for s in self._registry.get_active()]
            return json.dumps({
                "error": True,
                "message": f"Skill '{name}' not found. Available: {', '.join(active)}",
            })

        if not skill.is_active:
            return json.dumps({
                "error": True,
                "message": f"Skill '{name}' is disabled.",
            })

        body = self._registry.get_skill_body(name)
        if not body:
            return json.dumps({
                "error": True,
                "message": f"Skill '{name}' has empty body.",
            })

        logger.info("Loaded skill body for: %s (%d chars)", name, len(body))
        return body
