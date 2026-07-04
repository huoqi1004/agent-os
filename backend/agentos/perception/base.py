"""Perception base class (cross-platform)."""

from __future__ import annotations

import abc
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.core.models import WindowInfo, ElementInfo


class BasePerception(abc.ABC):
    """Abstract base for screen state perception."""

    @abc.abstractmethod
    def get_screen_summary(self, max_depth: int = 3) -> str:
        """Convert UI element tree to structured text summary."""

    @abc.abstractmethod
    def get_active_window_summary(self) -> str:
        """Get summary of the currently active window."""

    @abc.abstractmethod
    def get_window_by_title(self, title: str) -> "WindowInfo | None":
        """Find a window by its title substring."""
