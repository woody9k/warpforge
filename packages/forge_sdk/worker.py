"""The worker-side plugin contract (backlog P-3).

A Worker Fabric agent runs on a host that has no database, no FastAPI, and
no coordinator.  It cannot build the plugin registry — importing a plugin's
``register()`` drags the whole app layer onto a machine whose job is to
compute — but it still needs two things from plugins: the **self-test
suites** that prove a capability, and the **executor** that actually runs a
job of a given type.

So plugins declare a second, deliberately tiny entry point:

```toml
[project.entry-points."forge.worker"]
geometry = "forge_geometry.worker"
```

pointing at a module that exposes either or both of:

``SUITES``
    a list of ``SelftestSuite`` the agent may run to validate a capability.

``JOB_EXECUTORS``
    ``{job_type: callable}``.  The agent calls
    ``execute(payload, workdir) -> JobResult`` for a leased job of that
    type; the callable runs the domain pipeline, writes its bundle under
    ``workdir``, and returns where it put it.

That module must import cleanly with nothing but the plugin's own
dependencies.  If it imports the plugin's ``app`` package it will drag in
the store and FastAPI, and the agent will fail on a host that has no
database — which is exactly the separation this entry point exists to keep.

Before this existed the agent hardcoded ``forge_geometry.selftests`` and
``forge_geometry.app.runner``: every fabric job was assumed to be a geometry
experiment, so no other domain's work could run on the fleet at all, and a
newly installed plugin's suites were invisible.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from importlib import import_module
from importlib.metadata import entry_points
from typing import Any, Callable

log = logging.getLogger("forge.sdk.worker")

WORKER_ENTRY_POINT_GROUP = "forge.worker"


@dataclass(frozen=True)
class JobResult:
    """What an executor hands back to the agent.

    Deliberately small: the agent uploads the bundle and reports provenance;
    it does not interpret the work, and the coordinator re-verifies whatever
    arrives.  ``entity_id`` is the domain's id for the thing that was run —
    it goes into the attempt's provenance snapshot, where a human reads it.
    """

    #: Directory holding the finished bundle, inside the workdir it was given.
    bundle_dir: str
    #: The domain's id for what ran (experiment id, run id, …).
    entity_id: str
    #: Anything else the domain wants recorded on the attempt. JSON-safe.
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkerContribution:
    """One plugin's worker-side offering, as discovered on this host."""

    plugin_id: str
    module: str
    version: str = ""
    suites: tuple = ()
    job_executors: dict[str, Callable[..., JobResult]] = field(default_factory=dict)
    error: str = ""


def discover_worker_contributions() -> list[WorkerContribution]:
    """Load every ``forge.worker`` entry point, isolating failures.

    Failure isolation matters more here than on the coordinator: a worker
    host is often unattended, and one plugin that fails to import must not
    stop the agent from validating and running everything else.  A broken
    plugin is recorded and reported in the agent's inventory, not raised.
    """
    out: list[WorkerContribution] = []
    for ep in entry_points(group=WORKER_ENTRY_POINT_GROUP):
        try:
            module = import_module(ep.value)
        except Exception as exc:                      # noqa: BLE001 — isolate
            log.warning("worker plugin %r failed to import: %s", ep.name, exc)
            out.append(WorkerContribution(plugin_id=ep.name, module=ep.value,
                                          error=f"{type(exc).__name__}: {exc}"))
            continue
        executors = dict(getattr(module, "JOB_EXECUTORS", {}) or {})
        bad = [k for k, v in executors.items() if not callable(v)]
        for k in bad:
            executors.pop(k)
        contribution = WorkerContribution(
            plugin_id=ep.name,
            module=ep.value,
            version=str(getattr(module, "VERSION", "")),
            suites=tuple(getattr(module, "SUITES", ()) or ()),
            job_executors=executors,
            error=(f"ignored non-callable job executors: {sorted(bad)}"
                   if bad else ""),
        )
        out.append(contribution)
        log.info("worker plugin %r: %d suite(s), job types %s", ep.name,
                 len(contribution.suites), sorted(executors) or "none")
    return out
