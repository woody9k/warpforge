"""Access to plugin-owned persistence from platform code.

The v0.1 governed research loop executes the matter path directly, and
evidence verification reads both matter analyses and geometry experiments
(``docs/limitations.md`` P2).  Those rows belong to plugins, so the platform
cannot import their store modules — the dependency contracts forbid it, and
after the Phase 3 cutover the packages are not even installed unless the
operator installed the plugin.

This module is the single, honest seam: platform code asks for a domain's
storage by plugin id, gets it if that plugin is installed, and gets a clear
``DomainPluginRequired`` if it is not.  One place to look, one place to
delete when the observation envelope (backlog P-4) makes the loop
domain-neutral and retires this along with the TRACKED_DEBT entries.

It is deliberately *not* a general plugin-services registry: adding a
capability here should feel like adding to a debt ledger, because it is.
"""

from __future__ import annotations

import importlib
from types import ModuleType

#: plugin id -> the module that plugin exposes its persistence through.
_DOMAIN_STORES = {
    "matter": ("forge_matter.app.store",),
    "geometry": ("forge_geometry.app.store",),
}

#: plugin id -> the module that plugin exposes its pipeline through.  The
#: v0.1 governed loop compares matter analyses with the matter pipeline's own
#: comparison helpers; same debt, same retirement (backlog P-4).
_DOMAIN_RUNNERS = {
    "matter": ("forge_matter.app.runner",),
    "geometry": ("forge_geometry.app.runner",),
}


class DomainPluginRequired(RuntimeError):
    """An operation needs a plugin that is not installed or not active."""


def _load(plugin_id: str, table=None) -> ModuleType:
    candidates = (table or _DOMAIN_STORES)[plugin_id]
    for module_name in candidates:
        try:
            return importlib.import_module(module_name)
        except ModuleNotFoundError:
            continue
    raise DomainPluginRequired(
        f"this operation needs the {plugin_id!r} plugin, which is not "
        f"installed (looked for {', '.join(candidates)}). Install it from "
        f"the forge-experiments distribution, or use a workflow that does "
        f"not require that domain."
    )


def matter_store() -> ModuleType:
    """Matter persistence, from the installed matter plugin."""
    return _load("matter")


def geometry_store() -> ModuleType:
    """Geometry persistence, from the installed geometry plugin."""
    return _load("geometry")


def matter_runner() -> ModuleType:
    """Matter pipeline, from the installed matter plugin."""
    return _load("matter", _DOMAIN_RUNNERS)
