"""What this agent can run: self-test suites and job executors.

The agent must not build the coordinator's plugin registry — that would
drag FastAPI and the database layer onto worker hosts.  It reads the
worker-side entry point instead (``forge.worker``, see
``forge_sdk.worker``), which is deliberately tiny: suites and executors,
nothing that touches a store.

This module used to name ``forge_geometry.selftests`` in a literal tuple,
so a newly installed plugin's suites were invisible to every agent and only
the one domain the platform happened to know about could validate a
capability (backlog P-3).

How plugin code *reaches* a host is an operator act: install the plugin
distribution beside the agent (``agent-install.sh --plugin``).  An agent
with no plugin installed validates on the baseline suite alone — enough to
become schedulable for core work, and honest about the rest.
"""

from __future__ import annotations

import logging

from forge_fabric.selftests import BASELINE_SUITE
from forge_sdk.worker import discover_worker_contributions

log = logging.getLogger("forge.agent.suites")

#: Discovered once per process: an agent's installed plugins do not change
#: under it, and re-scanning entry points on every poll would be waste.
WORKER_PLUGINS = discover_worker_contributions()

AGENT_SUITES = [BASELINE_SUITE,
                *(suite for c in WORKER_PLUGINS for suite in c.suites)]

#: job_type -> executor, from whichever plugins are installed here.
JOB_EXECUTORS = {job_type: fn
                 for c in WORKER_PLUGINS
                 for job_type, fn in c.job_executors.items()}


def plugin_report() -> list[dict]:
    """What this host has installed, for the inventory it pushes.

    An operator debugging "why did this job never get placed?" needs to see
    which hosts carry which plugin — including one that failed to import,
    which is otherwise invisible.
    """
    return [{"id": c.plugin_id, "module": c.module, "version": c.version,
             "suites": [getattr(s, "name", "") for s in c.suites],
             "job_types": sorted(c.job_executors),
             "error": c.error}
            for c in WORKER_PLUGINS]
