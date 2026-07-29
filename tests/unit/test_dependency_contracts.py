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

GEOMETRY_FAMILY = {"forge_geometry", "forge_math", "forge_metrics",
                   "forge_validation", "forge_verify"}
DOMAIN_PACKAGES = GEOMETRY_FAMILY | {"forge_matter"}
ALL_FORGE = DOMAIN_PACKAGES | {"forge_domain", "forge_sdk", "forge_fabric",
                               "forge_sage", "forge_scoring"}

#: package -> forge packages it may import (its own name always allowed)
PACKAGE_RULES = {
    "forge_domain": set(),
    "forge_sdk": {"forge_domain"},
    "forge_fabric": {"forge_domain", "forge_sdk"},
    "forge_sage": {"forge_domain", "forge_sdk"},
    "forge_scoring": {"forge_domain"},  # scoring fn moves to geometry (D4/Phase 3)
    "forge_matter": {"forge_domain", "forge_sdk"},
    # geometry is one plugin family: its packages may import each other,
    # except forge_verify (independence invariant, tested separately).
    **{pkg: GEOMETRY_FAMILY | {"forge_domain", "forge_sdk"}
       for pkg in GEOMETRY_FAMILY},
}

#: _compat_ shims scheduled for Phase 5 removal — file -> allowed extra edge.
COMPAT_SHIMS = {
    "packages/forge_domain/__init__.py": {"forge_geometry"},
    "packages/forge_domain/entities.py": {"forge_geometry"},
}

#: App modules owned by a plugin (destined for forge-experiments, Phase 3);
#: they may import their own domain's packages.
PLUGIN_OWNED_APPS = {
    "apps/api/geometry.py", "apps/api/matter.py",
    "apps/coordinator/runner.py", "apps/coordinator/matter_runner.py",
    "apps/coordinator/queue_tasks_geometry.py",
    "apps/coordinator/sage_tools_geometry.py",
    "apps/coordinator/sage_tools_matter.py",
    "apps/coordinator/store_geometry.py", "apps/coordinator/store_matter.py",
    "apps/mcp/tools_geometry.py", "apps/mcp/tools_matter.py",
    # _compat_: explicit agent-side suite assembly until plugin distribution
    # to agents exists (see apps/agent/suites.py docstring).
    "apps/agent/suites.py",
}

#: Core app modules with a known domain edge, counted until paid down.
#: The v0.1 governed loop is matter-path-only by design (CLAUDE.md §9); its
#: run-state-machine handlers generalize with the observation envelope in
#: Phase 3.  file -> the exact set of domain packages it may touch.
TRACKED_DEBT = {
    "apps/coordinator/sage_repeat.py": {"forge_matter"},
    "apps/coordinator/sage_runtime.py": {"forge_matter"},
}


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


def test_package_import_rules():
    violations = []
    for rel, pkg, path in _package_files():
        allowed = PACKAGE_RULES[pkg] | {pkg} | COMPAT_SHIMS.get(rel, set())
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
        if rel in PLUGIN_OWNED_APPS:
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
    for rel, packages in {**TRACKED_DEBT,
                          **{k: v for k, v in COMPAT_SHIMS.items()}}.items():
        path = REPO / rel
        assert path.exists(), f"{rel} is gone; remove its exemption"
        remaining = _imports(path) & packages
        assert remaining, (
            f"{rel} no longer imports {sorted(packages)} — remove its "
            f"exemption so the contract tightens")


def test_plugin_owned_apps_list_is_current():
    for rel in PLUGIN_OWNED_APPS:
        assert (REPO / rel).exists(), f"{rel} moved or was deleted; update the list"
