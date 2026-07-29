"""Self-test suites this agent can run.

The agent must not build the coordinator's plugin registry — that would
drag FastAPI and the database layer onto worker hosts.  Instead it takes
the platform baseline suite and adds the suites of any plugin distribution
that happens to be installed alongside it.

How a remote host *gets* plugin code is the open question tracked as
backlog P-3 (plugin dists installed on agents, coordinator-verified
known-answer jobs, or bundle extension).  Until that is decided, an agent
with no plugin installed validates on the baseline suite alone — which is
enough to become schedulable.
"""

from __future__ import annotations

import importlib
import logging

from forge_fabric.selftests import BASELINE_SUITE

log = logging.getLogger("forge.agent.suites")

#: Modules a plugin distribution exposes its worker suites through.
_PLUGIN_SUITE_MODULES = ("forge_geometry.selftests",)


def _plugin_suites() -> list:
    suites = []
    for module_name in _PLUGIN_SUITE_MODULES:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError:
            continue  # that plugin is not installed on this host
        suites.extend(getattr(module, "SUITES", []))
        log.info("loaded worker suites from %s", module_name)
    return suites


AGENT_SUITES = [BASELINE_SUITE, *_plugin_suites()]
