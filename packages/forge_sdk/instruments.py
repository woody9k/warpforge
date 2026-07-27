"""Instrument (worker) selftest contract.

Forge owns instrument registration, lifecycle, health, and verification
(docs/platform-split-plan.md §5.3); plugins own what a capability must
*prove* before it is schedulable.  A ``SelftestSuite`` packages that proof:
a runner the agent executes on the worker host, and an optional
suite-specific ``verify`` hook the coordinator runs over the returned
evidence — on top of the structural verification forge_fabric always does.
Worker-reported success stays evidence to validate, never truth to trust.

Evidence dict shape (fabric-protocol.md §8): ``suite``, ``suite_version``,
``checks`` (list of {name, passed, detail, ...}), ``passed``, ``runtime_s``,
``environment``.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass
from importlib import metadata
from typing import Any, Callable


@dataclass(frozen=True)
class SelftestSuite:
    #: Capability this suite validates (e.g. "symbolic_sympy").
    capability: str
    #: Versioned suite identifier (e.g. "symbolic-cpu-v1").
    name: str
    version: str
    #: Runs on the worker host and returns the evidence dict.  None means
    #: the suite is defined but not runnable in this environment (e.g. a
    #: CUDA suite without GPU hardware) — agents skip it.
    runner: Callable[[], dict] | None
    #: Coordinator-side semantic checks over submitted evidence (tolerances,
    #: golden values).  Returns a list of problems; empty means clean.
    verify: Callable[[dict], list[str]] | None = None


def environment_fingerprint(packages: tuple[str, ...] = (
        "sympy", "numpy", "scipy", "pydantic")) -> dict[str, Any]:
    versions = {}
    for pkg in packages:
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = "missing"
    return {"python": platform.python_version(),
            "architecture": platform.machine(), "packages": versions}
