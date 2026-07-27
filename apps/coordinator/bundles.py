"""Core artifact-bundle machinery (platform-split Phase 2).

Forge owns artifact identity, checksums, storage location, and export
(docs/platform-split-plan.md §5.3); domain pipelines own what goes *into* a
bundle.  Extracted from ``apps/coordinator/runner.py`` so the geometry and
matter pipelines can move to their plugins without taking the platform's
bundle layer with them.

``EXPERIMENTS_DIR`` keeps its historical name and env-var semantics — it is
the bundle root for every pipeline, not just geometry experiments.
"""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

from apps.coordinator.provenance import file_checksum


def experiments_dir() -> Path:
    d = Path(os.environ.get("EXPERIMENTS_DIR",
                            Path(__file__).resolve().parents[2] / "experiments"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def checksummed_dump(path: Path, obj) -> str:
    """Write ``obj`` as indented JSON and return the file's sha256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=str))
    return file_checksum(path)


def export_bundle_zip(bundle_id: str) -> Path:
    bundle_dir = experiments_dir() / bundle_id
    if not (bundle_dir / "manifest.json").exists():
        raise FileNotFoundError(f"no bundle for experiment {bundle_id}")
    zip_path = bundle_dir / f"bundle-{bundle_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(bundle_dir.rglob("*")):
            if p.is_file() and p != zip_path:
                zf.write(p, p.relative_to(bundle_dir))
    return zip_path
