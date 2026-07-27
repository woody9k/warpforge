"""Capability self-test registry and coordinator-side evidence verification.

A capability is schedulable only after (a) the agent runs its suite and
(b) the coordinator independently checks the evidence.  Worker-reported
success is evidence to validate, not truth to trust.

Platform-split (Phase 2): the geometry known-answer suites that used to
live here moved to ``forge_geometry.selftests`` and register through the
plugin registry — fabric no longer imports any domain package.  What stays
core is the registry itself, the structural verification every suite gets,
and the **baseline suite**: a domain-free determinism probe that lets a
deployment with no plugins installed still move a worker past
``validating`` (capability ``baseline_execution``).
"""

from __future__ import annotations

import math
import time

from forge_domain.entities import content_hash
from forge_sdk.instruments import SelftestSuite, environment_fingerprint

__all__ = [
    "CAPABILITY_SUITES", "RUNNERS", "SUITE_VERSIONS",
    "BASELINE_SUITE", "SuiteRegistrationError",
    "register_capability_suite", "clear_plugin_suites",
    "verify_selftest_evidence", "environment_fingerprint",
]


# ------------------------------------------------------------ baseline suite

#: Golden values computed once and pinned: identical on every conforming
#: host because content_hash is canonical-JSON sha256 and math.fsum is
#: exactly rounded IEEE-754.  A mismatch means a broken or lying worker.
_HASH_PROBE = {"probe": "forge-baseline-v1", "values": [1, 2, 3],
               "nested": {"pi_digits": "3.14159"}}
_HASH_GOLDEN = "14a62d71abf91636fb350deb82d6fb0c0c28dfb220acb0d4804143568abdf21e"
_FSUM_GOLDEN = 2053.5305280685425


def _lcg_floats(n: int = 4096) -> list[float]:
    """Deterministic pseudo-random floats — plain integer LCG, no numpy/BLAS,
    so the result is bit-identical across platforms and library builds."""
    x, out = 1, []
    for _ in range(n):
        x = (1103515245 * x + 12345) % (2 ** 31)
        out.append(x / (2 ** 31))
    return out


def run_baseline_selftest() -> dict:
    """Domain-free worker probe: canonical hashing and float determinism."""
    t0 = time.monotonic()
    checks = [
        {"name": "content_hash_determinism",
         "passed": content_hash(_HASH_PROBE) == _HASH_GOLDEN,
         "detail": "canonical-JSON sha256 matches golden",
         "value": content_hash(_HASH_PROBE)},
        {"name": "float_determinism",
         "passed": math.fsum(_lcg_floats()) == _FSUM_GOLDEN,
         "detail": "exactly-rounded fsum matches golden",
         "value": math.fsum(_lcg_floats())},
        {"name": "monotonic_clock",
         "passed": time.monotonic() >= t0,
         "detail": "monotonic clock advances"},
    ]
    return {
        "suite": "baseline-cpu-v1",
        "suite_version": "1.0.0",
        "checks": checks,
        "passed": all(c["passed"] for c in checks),
        "runtime_s": time.monotonic() - t0,
        "environment": environment_fingerprint(),
    }


def _verify_baseline(evidence: dict) -> list[str]:
    """Recompute the goldens coordinator-side — the worker's word that its
    values matched is not accepted, its reported values are re-checked."""
    problems = []
    by_name = {c.get("name"): c for c in evidence.get("checks", [])}
    ch = by_name.get("content_hash_determinism", {})
    if ch.get("value") != _HASH_GOLDEN:
        problems.append(f"content hash {ch.get('value')!r} != golden")
    fs = by_name.get("float_determinism", {})
    if fs.get("value") != _FSUM_GOLDEN:
        problems.append(f"float determinism value {fs.get('value')!r} != golden")
    return problems


BASELINE_SUITE = SelftestSuite(
    capability="baseline_execution",
    name="baseline-cpu-v1",
    version="1.0.0",
    runner=run_baseline_selftest,
    verify=_verify_baseline,
)

_CORE_SUITES: dict[str, SelftestSuite] = {BASELINE_SUITE.name: BASELINE_SUITE}


# ----------------------------------------------------------------- registry
# Live views consumed by the coordinator and agents.  Mutated only in place
# (register/clear) so `from ... import CAPABILITY_SUITES` stays current.

#: capability name -> suite name
CAPABILITY_SUITES: dict[str, str] = {}
#: suite name -> version
SUITE_VERSIONS: dict[str, str] = {}
#: suite name -> runner (absent for defined-but-not-runnable suites)
RUNNERS: dict[str, object] = {}

_SUITES: dict[str, SelftestSuite] = {}


class SuiteRegistrationError(ValueError):
    """A plugin tried to register a suite fabric must refuse."""


def _install(suite: SelftestSuite) -> None:
    CAPABILITY_SUITES[suite.capability] = suite.name
    SUITE_VERSIONS[suite.name] = suite.version
    if suite.runner is not None:
        RUNNERS[suite.name] = suite.runner
    _SUITES[suite.name] = suite


def register_capability_suite(suite: SelftestSuite) -> None:
    """Add a plugin-contributed suite.  Refuses to shadow the core baseline
    (by suite name or capability) and refuses a name/capability already
    contributed differently; identical re-registration is a no-op."""
    if not isinstance(suite, SelftestSuite):
        raise SuiteRegistrationError(
            f"selftest suite must be a SelftestSuite, got {type(suite).__name__}")
    core_caps = {s.capability for s in _CORE_SUITES.values()}
    if suite.name in _CORE_SUITES or suite.capability in core_caps:
        raise SuiteRegistrationError(
            f"suite {suite.name!r} may not shadow a core suite or capability")
    existing = _SUITES.get(suite.name)
    if existing is not None and existing != suite:
        raise SuiteRegistrationError(
            f"suite {suite.name!r} is already registered differently")
    owner = CAPABILITY_SUITES.get(suite.capability)
    if owner is not None and owner != suite.name:
        raise SuiteRegistrationError(
            f"capability {suite.capability!r} is already validated by {owner!r}")
    _install(suite)


def clear_plugin_suites() -> None:
    """Reset the registry to core suites only (used before a re-sync)."""
    CAPABILITY_SUITES.clear()
    SUITE_VERSIONS.clear()
    RUNNERS.clear()
    _SUITES.clear()
    for suite in _CORE_SUITES.values():
        _install(suite)


clear_plugin_suites()


# ------------------------------------------------------------- verification

def verify_selftest_evidence(capability: str, evidence: dict) -> tuple[bool, list[str]]:
    """Coordinator-side check of agent-submitted evidence.  Structural checks
    for every suite (right suite, current version, checks present and passed,
    environment fingerprint), then the suite's own semantic ``verify`` hook
    (tolerances, golden values).  A worker cannot flip its own capability."""
    problems = []
    suite_name = CAPABILITY_SUITES.get(capability)
    if suite_name is None:
        return False, [f"no suite registered for capability {capability!r}"]
    if evidence.get("suite") != suite_name:
        problems.append(
            f"evidence is for suite {evidence.get('suite')!r}, expected {suite_name!r}")
    if evidence.get("suite_version") != SUITE_VERSIONS.get(suite_name):
        problems.append("suite version mismatch (update_required)")
    checks = evidence.get("checks", [])
    if not checks:
        problems.append("evidence contains no checks")
    for c in checks:
        if not c.get("passed"):
            problems.append(f"check {c.get('name')} failed: {c.get('detail')}")
    if not evidence.get("environment", {}).get("packages"):
        problems.append("missing environment fingerprint")
    suite = _SUITES.get(suite_name)
    if suite is not None and suite.verify is not None:
        problems.extend(suite.verify(evidence))
    return (not problems), problems
