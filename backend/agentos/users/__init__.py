"""Multi-user support package (Phase 4 / v2.0).

Provides user session management, per-user memory isolation,
and user-scoped configuration.
"""

from agentos.users.manager import UserManager, UserSession

__all__ = ["UserManager", "UserSession"]
