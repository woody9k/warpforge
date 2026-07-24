"""Capability self-test suites and coordinator-side evidence verification.

A capability is schedulable only after (a) the agent runs its suite and
(b) the coordinator independently checks the evidence. Worker-reported
success is evidence to validate, not truth to trust.

Suites v1 (fabric-protocol.md §8):
  symbolic-cpu-v1     Minkowski exact zeros + parser-security smoke
  numerical-cpu-v1    known-field evaluation with residual + finite policy
  numerical-cuda-v1   defined; requires GPU hardware (F-5/F-9)
"""

from __future__ import annotations

import platform
import time
from importlib import metadata

SUITE_VERSIONS = {
    "symbolic-cpu-v1": "1.0.0",
    "numerical-cpu-v1": "1.0.0",
    "numerical-cuda-v1": "1.0.0",  # defined, not runnable without GPU
}

CAPABILITY_SUITES = {
    "symbolic_sympy": "symbolic-cpu-v1",
    "numerical_numpy": "numerical-cpu-v1",
    "numerical_jax_cuda": "numerical-cuda-v1",
}


def environment_fingerprint() -> dict:
    versions = {}
    for pkg in ("sympy", "numpy", "scipy", "pydantic"):
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = "missing"
    return {"python": platform.python_version(),
            "architecture": platform.machine(), "packages": versions}


def run_symbolic_cpu_selftest() -> dict:
    """Minkowski tensors must be exactly zero; hostile parses must fail."""
    import sympy as sp
    from forge_math import compute_geometry
    from forge_metrics import builtin_metrics, load_metric_file
    from forge_metrics.parser import RestrictedParseError, parse_expression

    t0 = time.monotonic()
    checks = []

    pm = load_metric_file(builtin_metrics()["minkowski"])
    geo = compute_geometry(pm.matrix, pm.coords, simplify_level="full")
    n = geo.dim
    nonzero = sum(
        1 for a in range(n) for b in range(n) for c in range(n) for d in range(n)
        if sp.simplify(geo.riemann_up[a][b][c][d]) != 0)
    checks.append({"name": "minkowski_riemann_zero", "passed": nonzero == 0,
                   "detail": f"{nonzero} nonzero Riemann components"})
    checks.append({"name": "minkowski_einstein_zero",
                   "passed": all(sp.simplify(e) == 0 for e in geo.einstein),
                   "detail": "einstein tensor identically zero"})

    hostile_rejected = 0
    payloads = ["__import__('os')", "().__class__", "open('/etc/passwd')", "x.real"]
    for payload in payloads:
        try:
            parse_expression(payload, {"x": sp.Symbol("x")})
        except RestrictedParseError:
            hostile_rejected += 1
    checks.append({"name": "parser_security_smoke",
                   "passed": hostile_rejected == len(payloads),
                   "detail": f"{hostile_rejected}/{len(payloads)} payloads rejected"})

    return {
        "suite": "symbolic-cpu-v1",
        "suite_version": SUITE_VERSIONS["symbolic-cpu-v1"],
        "checks": checks,
        "passed": all(c["passed"] for c in checks),
        "runtime_s": time.monotonic() - t0,
        "environment": environment_fingerprint(),
    }


def run_numerical_cpu_selftest() -> dict:
    """Evaluate Schwarzschild Kretschmann on a grid vs the closed form."""
    import numpy as np
    import sympy as sp
    from forge_domain.entities import GridSpec
    from forge_math.numeric import evaluate_on_grid
    from forge_metrics import builtin_metrics, load_metric_file

    t0 = time.monotonic()
    pm = load_metric_file(builtin_metrics()["schwarzschild"])
    r = next(c for c in pm.coords if c.name == "r")
    spec = GridSpec(bounds={"r": (3.0, 10.0)}, resolution={"r": 64},
                    slice_values={"t": 0.0, "theta": np.pi / 2, "phi": 0.0})
    ev = evaluate_on_grid(pm.coords, spec, {"kretschmann": 48 / r**6})
    vals = ev.fields["kretschmann"].values
    expected = 48.0 / ev.axes["r"] ** 6
    residual = float(np.abs(vals - expected).max() / expected.max())
    finite_ok = bool(np.all(np.isfinite(vals)))

    # deliberate finite-policy probe: 1/(r-3) grid crossing its pole must flag
    probe = evaluate_on_grid(pm.coords, GridSpec(
        bounds={"r": (2.0, 4.0)}, resolution={"r": 33},
        slice_values={"t": 0.0, "theta": np.pi / 2, "phi": 0.0}),
        {"pole": 1 / (r - 3)})
    policy_ok = not probe.fields["pole"].finite

    checks = [
        {"name": "known_field_residual", "passed": residual < 1e-12,
         "detail": f"max relative residual {residual:.3e}", "residual": residual},
        {"name": "all_finite", "passed": finite_ok, "detail": "grid values finite"},
        {"name": "finite_value_policy", "passed": policy_ok,
         "detail": "non-finite field correctly flagged, not masked"},
    ]
    return {
        "suite": "numerical-cpu-v1",
        "suite_version": SUITE_VERSIONS["numerical-cpu-v1"],
        "checks": checks,
        "passed": all(c["passed"] for c in checks),
        "runtime_s": time.monotonic() - t0,
        "environment": environment_fingerprint(),
    }


RUNNERS = {
    "symbolic-cpu-v1": run_symbolic_cpu_selftest,
    "numerical-cpu-v1": run_numerical_cpu_selftest,
}


def verify_selftest_evidence(capability: str, evidence: dict) -> tuple[bool, list[str]]:
    """Coordinator-side check of agent-submitted evidence. Structural +
    semantic: right suite, current version, all checks passed, residuals
    within suite tolerance. A worker cannot flip its own capability."""
    problems = []
    suite = CAPABILITY_SUITES.get(capability)
    if suite is None:
        return False, [f"no suite registered for capability {capability!r}"]
    if evidence.get("suite") != suite:
        problems.append(f"evidence is for suite {evidence.get('suite')!r}, expected {suite!r}")
    if evidence.get("suite_version") != SUITE_VERSIONS.get(suite):
        problems.append("suite version mismatch (update_required)")
    checks = evidence.get("checks", [])
    if not checks:
        problems.append("evidence contains no checks")
    for c in checks:
        if not c.get("passed"):
            problems.append(f"check {c.get('name')} failed: {c.get('detail')}")
        if c.get("name") == "known_field_residual" and \
                not (isinstance(c.get("residual"), (int, float)) and c["residual"] < 1e-12):
            problems.append(f"residual {c.get('residual')} outside tolerance 1e-12")
    if not evidence.get("environment", {}).get("packages"):
        problems.append("missing environment fingerprint")
    return (not problems), problems
