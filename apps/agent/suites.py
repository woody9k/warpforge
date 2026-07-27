"""Self-test suites this agent can run.

_compat_ (platform-split Phase 2): the agent source bundle still ships every
in-repo plugin, so the suite list is assembled by explicit import — the
agent must NOT build the coordinator's plugin registry, which would drag
FastAPI onto worker hosts.  When the domains move to forge-experiments
(Phase 3), this assembly is replaced by plugin distribution to agents;
tracked in docs/backlog.md.
"""

from __future__ import annotations

from forge_fabric.selftests import BASELINE_SUITE
from forge_geometry.selftests import SUITES as _GEOMETRY_SUITES

AGENT_SUITES = [BASELINE_SUITE, *_GEOMETRY_SUITES]
