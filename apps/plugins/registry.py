"""Process-wide plugin registry (platform-split Phase 2).

Both entry paths into the platform — the FastAPI app and any process that
dispatches SAGE tools directly (the MCP server, the scheduler, tests) — need
the same view of installed plugins.  ``get_registry`` builds it once per
process: register the built-in domain plugins, discover external
``forge.plugins`` entry points, then sync SAGE tool specs into the
server-side allowlist.

The sync is where plugin tool contributions meet SAGE policy, and it is
deliberately unforgiving: a plugin whose tool shadows a core tool, or
collides with another plugin's tool, is disabled on the spot and its
contributions withdrawn — policy stays outside both the model *and* the
plugin.  The registry rebuild always starts from a clean core-only
allowlist, so a plugin disabled since the last build leaves no stale specs
behind.
"""

from __future__ import annotations

import logging

from forge_sdk import PluginRegistry

log = logging.getLogger("forge.plugins")

_registry: PluginRegistry | None = None


def get_registry() -> PluginRegistry:
    global _registry
    if _registry is None:
        _registry = _build()
    return _registry


def reset_registry() -> None:
    """Testing hook: drop the memo so the next access rebuilds."""
    global _registry
    _registry = None


def _build() -> PluginRegistry:
    # Imported here, not at module top: the plugin declarations import
    # coordinator modules that themselves resolve tools through us.
    from apps.api.geometry import plugin as geometry_plugin
    from apps.api.matter import plugin as matter_plugin

    registry = PluginRegistry()
    registry.register_plugin(geometry_plugin)
    registry.register_plugin(matter_plugin)
    registry.discover()  # external forge.plugins entry points + finalize
    _sync_sage_tools(registry)
    _sync_selftest_suites(registry)
    return registry


def _sync_selftest_suites(registry: PluginRegistry) -> None:
    """Install active plugins' selftest suites into fabric's registry.

    Same discipline as the SAGE tool sync: restart from core-only (the
    baseline suite), disable a plugin whose suite is refused, and re-sync
    without it."""

    from forge_fabric.selftests import (
        SuiteRegistrationError, clear_plugin_suites, register_capability_suite,
    )

    while True:
        clear_plugin_suites()
        offender: str | None = None
        error: str | None = None
        for pid, suite in registry.selftest_suites():
            try:
                register_capability_suite(suite)
            except SuiteRegistrationError as exc:
                offender, error = pid, str(exc)
                break
        if offender is None:
            return
        registry.disable_plugin(offender, f"selftest suite refused: {error}")


def _sync_sage_tools(registry: PluginRegistry) -> None:
    """Install active plugins' ToolSpecs into forge_sage's allowlist.

    Restarts from core-only on every sync.  A refused spec (shadowing a core
    tool, colliding with another plugin, or not a ToolSpec at all) disables
    the offending plugin and re-syncs without it, so one bad contribution
    never blocks the others.
    """

    from forge_sage.tools import (
        ToolRegistrationError, clear_plugin_tools, register_plugin_tool,
    )

    while True:
        clear_plugin_tools()
        offender: str | None = None
        error: str | None = None
        for pid, spec, _handler in registry.sage_tools():
            try:
                register_plugin_tool(spec)
            except ToolRegistrationError as exc:
                offender, error = pid, str(exc)
                break
        if offender is None:
            return
        registry.disable_plugin(offender, f"sage tool refused: {error}")
