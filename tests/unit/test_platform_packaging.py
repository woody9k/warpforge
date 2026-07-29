"""Platform distribution + data-root resolution (platform-split Phase 3).

The experiments repository consumes the platform as an installed
distribution, so `apps.*` must ship with `forge_*`, the version lookup must
survive the dist rename, and code reading runtime data files must fail with
an actionable message when it is running somewhere those files do not exist.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _pyproject() -> dict:
    return tomllib.loads((REPO / "pyproject.toml").read_bytes().decode())


def test_distribution_is_named_forge_platform():
    assert _pyproject()["project"]["name"] == "forge-platform"


def test_apps_is_part_of_the_distribution():
    """Plugins call platform services through apps.* (coordinator store,
    bundles, plugin registry); a dist without apps cannot be consumed."""
    find = _pyproject()["tool"]["setuptools"]["packages"]["find"]
    assert "." in find["where"] and "packages" in find["where"]
    assert any(pattern.startswith("apps") for pattern in find["include"])


def test_platform_version_survives_the_rename():
    from forge_sdk.registry import PLATFORM_DISTRIBUTIONS, platform_version

    assert PLATFORM_DISTRIBUTIONS[0] == "forge-platform"
    assert "metric-forge" in PLATFORM_DISTRIBUTIONS  # legacy env tolerated
    assert platform_version()  # never raises, even with no dist installed


def test_data_root_prefers_env_override(monkeypatch, tmp_path):
    from apps.paths import DATA_ROOT_ENV, data_root

    monkeypatch.setenv(DATA_ROOT_ENV, str(tmp_path))
    assert data_root() == tmp_path
    monkeypatch.delenv(DATA_ROOT_ENV)
    # The platform's own runtime data (SAGE role prompts) ships as package
    # data now; data_root remains for plugin-supplied directories and the
    # installer sources, so assert on something it still owns.
    assert (data_root() / "scripts").is_dir()  # source checkout


def test_missing_data_dir_fails_with_instructions(monkeypatch, tmp_path):
    """The wheel-install failure mode: a bare FileNotFoundError five frames
    deep is what disabled both plugins the first time; the error must say
    what to do."""
    from apps.paths import DataRootMissing, data_dir

    monkeypatch.setenv("FORGE_DATA_ROOT", str(tmp_path))
    with pytest.raises(DataRootMissing) as excinfo:
        data_dir("prompts")
    message = str(excinfo.value)
    assert "FORGE_DATA_ROOT" in message
    assert "pip install -e" in message


def test_extras_hints_name_the_current_distribution():
    """User-facing 'install the extra' messages must name a dist that
    actually exists, or the instruction is a dead end."""
    offenders = []
    for path in sorted((REPO / "apps").rglob("*.py")):
        text = path.read_text()
        if "metric-forge[" in text:
            offenders.append(path.relative_to(REPO).as_posix())
    assert not offenders, f"stale dist name in extras hints: {offenders}"
