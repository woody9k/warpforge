"""Agent installer distribution endpoints.

Serves the one-liner installer script (coordinator URL pre-filled from the
request) and a checksummed tarball of exactly the source the agent needs —
no database code, no service stack. The script verifies the bundle's sha256
before extracting; both are served from the same origin, so this is
transfer-integrity protection (trust-on-first-use for the origin itself is
addressed in the threat model: front the coordinator with TLS).
"""

from __future__ import annotations

import hashlib
import tarfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from apps.coordinator.fabric_runtime import data_dir
from apps.coordinator.provenance import source_commit

router = APIRouter(tags=["install"])

_REPO = Path(__file__).resolve().parents[2]

#: Exactly what the agent needs — reviewed allowlist, not "the whole repo".
#: Platform only: the pipelines that execute jobs belong to plugins, and how
#: a worker host obtains plugin code is an open design question (backlog
#: P-3).  Until it is answered, an agent built from this bundle validates on
#: the baseline suite and can run any core work; domain jobs need the plugin
#: distribution installed on the host as well.
BUNDLE_PATHS = [
    "pyproject.toml",
    "docker/requirements-agent.txt",
    "packages",
    "apps/__init__.py",
    "apps/agent",
    "apps/coordinator/__init__.py",
    "apps/coordinator/provenance.py",
]


def _build_bundle() -> Path:
    """Build (and cache per source commit) the agent source tarball.

    The archive is byte-deterministic (gzip mtime=0, zeroed entry mtimes,
    sorted directory walk) so repeated builds — including every request when
    the commit is unknown — always hash identically. A time-stamped gzip
    header once made the .sha256 endpoint disagree with the bundle it was
    describing; determinism is the fix, not caching.
    """
    import gzip

    commit = source_commit()
    cache = data_dir() / f"agent-bundle-{commit[:12]}.tar.gz"
    if cache.exists() and commit != "unknown":
        return cache
    tmp = cache.with_suffix(".tmp")
    with open(tmp, "wb") as raw, \
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w") as tf:
        for rel in BUNDLE_PATHS:
            src = _REPO / rel
            if not src.exists():
                raise HTTPException(500, f"bundle source missing: {rel}")
            tf.add(src, arcname=rel, filter=_clean)
    tmp.rename(cache)
    return cache


def _clean(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    name = Path(info.name).name
    if name == "__pycache__" or name.endswith(".pyc") or name.startswith("."):
        return None
    if "__pycache__" in info.name:
        return None
    info.uid = info.gid = 0
    info.uname = info.gname = "forge"
    info.mtime = 0  # deterministic archive bytes
    return info


@router.get("/install/agent.sh", response_class=PlainTextResponse)
def installer_script(request: Request) -> str:
    script = (_REPO / "scripts" / "agent-install.sh").read_text()
    base = str(request.base_url).rstrip("/")
    return script.replace("__COORDINATOR_URL__", base)


@router.get("/install/agent.ps1", response_class=PlainTextResponse)
def installer_script_windows(request: Request) -> str:
    script = (_REPO / "scripts" / "agent-install.ps1").read_text()
    base = str(request.base_url).rstrip("/")
    return script.replace("__COORDINATOR_URL__", base)


@router.get("/install/agent-bundle.tar.gz")
def agent_bundle() -> FileResponse:
    return FileResponse(_build_bundle(), media_type="application/gzip",
                        filename="agent-bundle.tar.gz")


@router.get("/install/agent-bundle.sha256", response_class=PlainTextResponse)
def agent_bundle_checksum() -> str:
    return hashlib.sha256(_build_bundle().read_bytes()).hexdigest()
