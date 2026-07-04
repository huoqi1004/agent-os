"""Security Audit Plugin: intercepts sensitive actions."""

from __future__ import annotations

import logging
from agentos.core.sensitive import is_sensitive, get_sensitive_reason
from agentos.plugins.manager import PluginManager, HookResult

logger = logging.getLogger(__name__)


class SecurityAuditPlugin:
    """Pre-tool-call hook that flags sensitive actions for confirmation."""

    def _register_hooks(self, pm: PluginManager) -> None:
        pm.register_hook("pre_tool_call", self.audit, priority=100, name="security_audit")

    def audit(self, context: dict) -> HookResult:
        """Check if the action is sensitive and requires confirmation."""
        task = context.get("task")
        if task and is_sensitive(task):
            reason = get_sensitive_reason(task)
            logger.info("Sensitive action detected: %s", reason)
            return HookResult(require_confirmation=True, message=reason)
        return HookResult()
