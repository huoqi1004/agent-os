"""Skill Marketplace package (Phase 4 / v2.0).

Enables discovery, installation, and management of Skill packages from
a remote or local registry. Supports the agentskills.io standard.
"""

from agentos.marketplace.registry import SkillMarketplace, MarketEntry

__all__ = ["SkillMarketplace", "MarketEntry"]
