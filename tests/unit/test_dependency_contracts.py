"""Dependency-direction contracts (platform-split plan §4, Phase 2 step 10).

The whole platform split reduces to import rules; this suite makes them CI
law.  Static AST analysis over every module — lazy (function-level) imports
count, because a dependency deferred is still a dependency.

Allowed direction:

    plugins  →  forge_sdk + forge_domain (+ intra-plugin family)
    forge_sage / forge_fabric  →  forge_domain + forge_sdk
    forge_sdk  →  forge_domain
    forge_domain  →  nothing
    packages  →  never apps

Known, deliberate exceptions are pinned in TRACKED_DEBT / compat-shim sets
below so they are counted and cannot silently grow.  Removing an entry when
the debt is paid is the *only* legitimate edit to those sets.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: Domain packages live in the forge-experiments repository.  The platform
#: must never import one: after the Phase 3 cutover they are not even
#: installed unless an operator installed the plugin.
DOMAIN_PACKAGES = {"forge_geometry", "forge_math", "forge_metrics",
                   "forge_validation", "forge_verify", "forge_matter",
                   "forge_scoring"}
PLATFORM_PACKAGES = {"forge_domain", "forge_sdk", "forge_fabric", "forge_sage"}
ALL_FORGE = DOMAIN_PACKAGES | PLATFORM_PACKAGES

#: package -> forge packages it may import (its own name always allowed)
PACKAGE_RULES = {
    "forge_domain": set(),
    "forge_sdk": {"forge_domain"},
    "forge_fabric": {"forge_domain", "forge_sdk"},
    "forge_sage": {"forge_domain", "forge_sdk"},
}

#: Modules allowed to name a domain package, and only as a *string* resolved
#: at runtime (importlib) — never a real import.  One seam remains: the MCP
#: resource surface.
#:
#: Two left recently, and both were real bugs rather than tidy-ups.
#: ``domain_store`` went with P-4 (the governed loop and evidence
#: verification drive a plugin-supplied ``ExperimentProtocol``), and the
#: agent's pair went with P-3 — it named ``forge_geometry`` in two literal
#: strings, so a new plugin's self-test suites were invisible to every agent
#: and *every* fabric job was assumed to be a geometry experiment.  The agent
#: reads the ``forge.worker`` entry point now and names no domain.
RUNTIME_RESOLUTION_ALLOWED = {
    "apps/mcp/resources.py",
}

#: Empty since P-4 (2026-07-29): the governed loop drives a plugin-supplied
#: experiment protocol instead of matter's method, so no platform module is
#: typed against a domain at all.  New entries need a written rationale and
#: are expected to be removed again, not to accumulate.
TRACKED_DEBT: dict[str, set[str]] = {}


def _imports(path: Path) -> set[str]:
    """Top-level names imported anywhere in the file, lazy imports included."""
    tree = ast.parse(path.read_text())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def _package_files():
    for path in sorted((REPO / "packages").rglob("*.py")):
        yield path.relative_to(REPO).as_posix(), path.parts[len(REPO.parts) + 1], path


def test_platform_ships_no_domain_packages():
    """The cutover's headline property: this repository contains no physics."""
    # *.egg-info is build metadata an editable install leaves behind, not a
    # package. Without this the contract fails in any checkout that has been
    # pip-installed editable — i.e. every developer's, but not CI's.
    present = {p.name for p in (REPO / "packages").iterdir()
               if p.is_dir() and not p.name.endswith(".egg-info")}
    assert not (present & DOMAIN_PACKAGES), (
        f"domain packages found in the platform: {sorted(present & DOMAIN_PACKAGES)}")
    assert present == PLATFORM_PACKAGES


def test_package_import_rules():
    violations = []
    for rel, pkg, path in _package_files():
        allowed = PACKAGE_RULES[pkg] | {pkg}
        bad = (_imports(path) & ALL_FORGE) - allowed
        if bad:
            violations.append(f"{rel} imports {sorted(bad)}")
    assert not violations, "\n".join(violations)


def test_no_package_imports_apps():
    violations = [rel for rel, _pkg, path in _package_files()
                  if "apps" in _imports(path)]
    assert not violations, f"packages importing apps: {violations}"


def test_forge_verify_never_imports_forge_math():
    """Scientific-integrity invariant, not just architecture: forge_verify is
    the independent backend (B-2).  Sharing code with forge_math would make
    'independently_verified' a lie."""
    for path in sorted((REPO / "packages" / "forge_verify").rglob("*.py")):
        assert "forge_math" not in _imports(path), path


def test_core_apps_do_not_import_domain_packages():
    violations = []
    for path in sorted((REPO / "apps").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        if rel in RUNTIME_RESOLUTION_ALLOWED:
            continue
        allowed = TRACKED_DEBT.get(rel, set())
        bad = (_imports(path) & DOMAIN_PACKAGES) - allowed
        if bad:
            violations.append(f"{rel} imports {sorted(bad)}")
    assert not violations, (
        "core app modules gained domain imports (move the code to a "
        "plugin-owned module or, if truly unavoidable, add a TRACKED_DEBT "
        "entry with a rationale):\n" + "\n".join(violations))


def test_tracked_debt_entries_still_exist():
    """A paid-down debt must leave the ledger — a stale exemption is a hole
    the contract no longer covers."""
    for rel, packages in TRACKED_DEBT.items():
        path = REPO / rel
        assert path.exists(), f"{rel} is gone; remove its exemption"
        remaining = _imports(path) & packages
        assert remaining, (
            f"{rel} no longer imports {sorted(packages)} — remove its "
            f"exemption so the contract tightens")


def test_domain_names_appear_only_as_runtime_resolution():
    """Where the platform must reach an installed plugin it does so by
    *name*, resolved at runtime, from a listed seam — never by import."""
    violations = []
    for path in sorted((REPO / "apps").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        if rel in RUNTIME_RESOLUTION_ALLOWED or rel in TRACKED_DEBT:
            continue
        bad = _imports(path) & DOMAIN_PACKAGES
        if bad:
            violations.append(f"{rel} imports {sorted(bad)}")
    assert not violations, (
        "platform modules import domain packages, which are not installed "
        "unless an operator installed the plugin:\n" + "\n".join(violations))


def test_runtime_resolution_seams_still_exist():
    for rel in RUNTIME_RESOLUTION_ALLOWED:
        assert (REPO / rel).exists(), f"{rel} is gone; remove it from the list"


