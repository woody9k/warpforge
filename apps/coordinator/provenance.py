"""Provenance capture: everything needed to reproduce an experiment."""

from __future__ import annotations

import hashlib
import os
import subprocess
from importlib import metadata
from pathlib import Path

TRACKED_PACKAGES = ("sympy", "numpy", "scipy", "pydantic", "pyyaml", "jsonschema")


def source_commit() -> str:
    if env := os.environ.get("FORGE_SOURCE_COMMIT"):
        return env
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5,
            cwd=Path(__file__).resolve().parents[2],
        )
        return out.stdout.strip() if out.returncode == 0 else "unknown"
    except Exception:
        return "unknown"


def container_image_digest() -> str:
    return os.environ.get("FORGE_IMAGE_DIGEST", "not-containerized")


def dependency_versions() -> dict[str, str]:
    versions = {}
    for pkg in TRACKED_PACKAGES:
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = "not-installed"
    return versions


def file_checksum(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
