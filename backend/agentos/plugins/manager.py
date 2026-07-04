"""Plugin Manager: Hermes-style lifecycle hooks."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)

# Hook types
HOOK_TYPES = [
    "pre_tool_call",          # before tool execution (can veto)
    "post_tool_call",         # after tool execution
    "transform_tool_result",  # transform tool result
    "on_step_start",          # step started
    "on_step_end",            # step ended
    "on_session_start",       # session started
    "on_session_end",         # session ended
    "on_error",               # error occurred
    "register_command",       # register custom slash command
]


@dataclass
class HookResult:
    """Result from a hook execution."""
    veto: bool = False                # if True, stop execution
    require_confirmation: bool = False  # require user confirmation
    transformed_result: Any = None    # transformed result (for transform hooks)
    message: str = ""


@dataclass
class HookEntry:
    """A registered hook."""
    callback: Callable
    priority: int = 0
    name: str = ""


class PluginManager:
    """Manages plugin registration and hook execution.

    Hermes-style: plugins register callbacks for lifecycle events.
    Hooks are executed in priority order (higher = earlier).
    """

    def __init__(self) -> None:
        self._hooks: dict[str, list[HookEntry]] = {t: [] for t in HOOK_TYPES}
        self._plugins: dict[str, object] = {}

    def register_hook(self, hook_name: str, callback: Callable,
                      priority: int = 0, name: str = "") -> None:
        """Register a hook callback."""
        if hook_name not in self._hooks:
            logger.warning("Unknown hook type: %s", hook_name)
            return
        entry = HookEntry(callback=callback, priority=priority, name=name or callback.__name__)
        self._hooks[hook_name].append(entry)
        # Sort by priority descending (higher runs first)
        self._hooks[hook_name].sort(key=lambda e: -e.priority)

    def register_plugin(self, name: str, plugin: object) -> None:
        """Register a plugin instance."""
        self._plugins[name] = plugin
        # Call plugin's _register_hooks if it exists
        if hasattr(plugin, "_register_hooks"):
            plugin._register_hooks(self)

    async def run_hooks(self, hook_name: str, context: dict) -> HookResult:
        """Execute all registered hooks for a given event.
        
        Returns aggregated HookResult. If any hook returns veto=True,
        execution stops and the veto is propagated.
        """
        result = HookResult()
        entries = self._hooks.get(hook_name, [])

        for entry in entries:
            try:
                hook_result = entry.callback(context)
                if hook_result is None:
                    continue
                if isinstance(hook_result, HookResult):
                    if hook_result.veto:
                        result.veto = True
                        result.message = hook_result.message
                        break
                    if hook_result.require_confirmation:
                        result.require_confirmation = True
                    if hook_result.transformed_result is not None:
                        result.transformed_result = hook_result.transformed_result
                        context["result"] = hook_result.transformed_result
            except Exception:
                logger.exception("Hook '%s' failed", entry.name)

        return result

    def get_registered_plugins(self) -> list[str]:
        return list(self._plugins.keys())

    def get_hooks(self, hook_name: str) -> list[HookEntry]:
        return self._hooks.get(hook_name, [])
