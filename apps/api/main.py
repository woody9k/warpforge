"""Metric Forge HTTP API (v1).

Long-running computation always goes through the worker queue; API handlers
only validate, persist, enqueue, and read.  Set FORGE_EAGER=1 to execute
experiments synchronously in-process (used for tests and no-Redis dev runs —
an explicit mode, never a silent fallback).
"""

from __future__ import annotations

import logging
import os
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from apps.coordinator import store
from apps.coordinator.bundles import experiments_dir

log = logging.getLogger("forge.api")
app = FastAPI(title="Metric Forge", version="0.4.0",
              description="Computational GR platform — v1 API")

EAGER = os.environ.get("FORGE_EAGER") == "1"


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    trace_id = request.headers.get("x-trace-id", uuid.uuid4().hex[:16])
    response = await call_next(request)
    response.headers["x-trace-id"] = trace_id
    return response


# ------------------------------------------------------------------- system

@app.get("/api/v1/queue-workers")
def get_queue_workers() -> list[dict]:
    """Legacy Celery worker heartbeats (pre-fabric execution path).
    The Worker Fabric fleet lives at /api/v1/workers."""
    return store.list_workers()


@app.get("/api/v1/health")
def health() -> dict:
    checks = {"database": False, "experiments_dir": False}
    try:
        # Probe a core table: health must not depend on any plugin's schema
        # (it used to read the geometry experiments table, which made the
        # platform report "degraded" whenever geometry was not installed).
        store.list_worker_hosts()
        checks["database"] = True
    except Exception as exc:
        checks["database_error"] = str(exc)
    try:
        # experiments_dir() creates the directory, so it can raise on an
        # unwritable or misconfigured EXPERIMENTS_DIR. Outside this guard that
        # turned the health endpoint into a 500 — exactly the failure mode a
        # health check exists to report rather than reproduce.
        checks["experiments_dir"] = experiments_dir().is_dir()
    except Exception as exc:
        checks["experiments_dir_error"] = str(exc)
    ok = checks["database"] and checks["experiments_dir"]
    # Ask the gateway, not the environment. Reading FORGE_SAGE_PROVIDER
    # directly was correct while it was the only way to choose a provider;
    # since the choice can be stored (#91) it made this endpoint report
    # "mock" on a deployment actually running a local model — a health check
    # that misreports the thing an operator most wants confirmed.
    sage: dict = {}
    try:
        from apps.coordinator import sage_gateway
        sage["provider"] = sage_gateway.active_provider_spec()
        sage["provider_source"] = sage_gateway.active_provider_source()
    except Exception as exc:
        # Degrade loudly and locally: the rest of the health payload is still
        # worth returning, but never as a plausible-looking "mock".
        sage["provider_error"] = str(exc)
    try:
        programs = store.list_programs(limit=500)
        sage["programs"] = len(programs)
        sage["programs_by_status"] = {}
        for p in programs:
            s = p.get("status", "unknown")
            sage["programs_by_status"][s] = sage["programs_by_status"].get(s, 0) + 1
        sage["pending_approvals"] = len(store.pending_approvals())
    except Exception as exc:  # health must degrade loudly, never 500
        sage["error"] = str(exc)
    return {"status": "ok" if ok else "degraded", "checks": checks,
            "eager_mode": EAGER, "sage": sage,
            # Reported so an operator cannot leave authentication off by
            # accident: "off" on a stack that binds every interface is the
            # posture this whole subsystem exists to end.
            "auth": _auth_posture(),
            "plugins": plugin_registry.report(), "version": "0.4.0"}


def _auth_posture() -> dict:
    from apps.coordinator import auth as auth_svc

    try:
        return {"mode": auth_svc.mode(), "users": store.count_users()}
    except Exception as exc:                       # misconfigured or no schema
        return {"mode": "unknown", "error": str(exc)}


# ------------------------------------------------ experiment domain plugins
# The geometry and matter domains contribute their routers through the
# plugin registry rather than being imported by the shell as peers.  They
# are registered explicitly while they live in this dist; external plugins
# are discovered via forge.plugins entry points.  A failed or disabled
# plugin is reported in /api/v1/health, never a startup failure.

from apps.plugins.registry import get_registry  # noqa: E402
from forge_sdk import PLUGIN_ENTRY_POINT_GROUP  # noqa: E402

# Process-wide: the same registry SAGE tool dispatch and the MCP server see
# (apps/plugins/registry.py builds it once and syncs tool specs into policy).
plugin_registry = get_registry()
for _router in plugin_registry.api_routers():
    app.include_router(_router)
app.state.plugin_registry = plugin_registry


# Plugin UI: each active plugin's browser module is served from its own
# package, and the shell fetches this list at boot.  index.html therefore
# carries no plugin script tags — installing a plugin is what puts its
# views on the page.
_PLUGIN_UI_MODULES = {name: path for _pid, path, name
                      in plugin_registry.ui_modules()}


@app.get("/api/v1/plugins")
def get_plugins() -> dict:
    """Installed plugins, what they contributed, and why any are disabled.

    Read-only by design.  Installing a plugin is executing code as this
    process, so acquisition is an operator act outside the API — see
    docs/plugin-installation-design.md for the staged plan and the
    authentication it depends on.
    """
    return {
        "platform_version": plugin_registry.forge_version,
        "entry_point_group": PLUGIN_ENTRY_POINT_GROUP,
        "plugins": plugin_registry.report(),
    }


@app.get("/api/v1/ui/plugin-modules")
def get_plugin_ui_modules() -> list[dict]:
    return [{"plugin": pid, "url": f"/plugin-ui/{name}"}
            for pid, _path, name in plugin_registry.ui_modules()]


@app.get("/plugin-ui/{name}")
def get_plugin_ui_module(name: str):
    from fastapi.responses import FileResponse as _FileResponse
    from fastapi import HTTPException as _HTTPException

    path = _PLUGIN_UI_MODULES.get(name)
    if path is None:
        raise _HTTPException(404, f"no plugin UI module {name!r}")
    return _FileResponse(path, media_type="application/javascript",
                         headers={"cache-control": "no-cache"})


# ------------------------------------------------------------ worker fabric

from apps.api.agents import router as agents_router  # noqa: E402
from apps.api.fabric import router as fabric_router  # noqa: E402
from apps.api.install import router as install_router  # noqa: E402

app.include_router(fabric_router)
app.include_router(agents_router)
app.include_router(install_router)


# ------------------------------------------------------------------- sage

from apps.api.sage import router as sage_router  # noqa: E402
from apps.api.sage_admin import router as sage_admin_router  # noqa: E402

app.include_router(sage_router)
app.include_router(sage_admin_router)


# --------------------------------------------------------- authentication

from apps.api.auth import router as auth_router  # noqa: E402
from apps.api import auth as auth_api  # noqa: E402

app.include_router(auth_router)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Refuse anything that is not proven, unless it is on the public list.

    A middleware rather than a per-route dependency: the failure mode of
    forgetting a dependency is a silently public endpoint, while the failure
    mode here is a route that is protected until somebody deliberately
    exempts it.  The exemption list lives in ``apps/api/auth.py`` where a
    test reads it.
    """
    from apps.coordinator import auth as auth_svc

    request.state.principal = None
    try:
        required = auth_svc.enabled()
    except auth_svc.AuthError as exc:
        # A misconfigured FORGE_AUTH must not fail *open*.
        return JSONResponse({"detail": str(exc)}, status_code=500)

    principal = auth_api.principal_from_request(request)
    request.state.principal = principal

    if required and not auth_api.is_public(request.url.path):
        if principal is None:
            return JSONResponse({"detail": "authentication required"},
                                status_code=401)
        if auth_api.requires_admin(request.method, request.url.path) \
                and not principal.is_admin:
            return JSONResponse(
                {"detail": "this action requires an administrator"},
                status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") \
                and not principal.may_write:
            return JSONResponse({"detail": "this account is read-only"},
                                status_code=403)

    if principal is not None:
        # Every version row written while handling this request carries the
        # *proven* identity, not a name the caller typed into a request body.
        # Handlers still label what they were doing; the two are combined.
        with store.authenticated_as(principal.label()):
            return await call_next(request)
    return await call_next(request)


from contextlib import asynccontextmanager  # noqa: E402
import asyncio  # noqa: E402


#: How often the API process offers pending fabric jobs and sweeps silent
#: hosts.  Matches the agent heartbeat cadence so a recovered host is
#: offered work within one interval.  Disabled under FORGE_EAGER (tests /
#: no-broker) and when FORGE_DISABLE_FABRIC_SWEEP=1.
FABRIC_SWEEP_INTERVAL_S = float(os.environ.get("FORGE_FABRIC_SWEEP_S", "15"))


async def _fabric_sweep_loop() -> None:
    """Background: missed-heartbeat sweep + pending-job dispatch.

    Exists so fabric jobs make progress without a human hitting the Admin
    "Run scheduler sweep" button after every POST /jobs.  Job create also
    dispatches immediately; this loop covers the recovery path (host came
    back online after a job was already pending).
    """
    from apps.coordinator import fabric_runtime as rt
    while True:
        try:
            await asyncio.to_thread(rt.process_missed_heartbeats)
            await asyncio.to_thread(rt.dispatch_pending_jobs)
        except Exception:  # pragma: no cover — never take the API down
            log.exception("fabric sweep failed")
        await asyncio.sleep(FABRIC_SWEEP_INTERVAL_S)


@asynccontextmanager
async def _lifespan(app):
    """Mint the local agent's bootstrap token and start the fabric sweep.

    The coordinator no longer self-enrols as a WorkerHost (F-14): it mints a
    single-use enrollment token into the shared data directory instead, and a
    real agent process uses it to enroll the host over the ordinary API.
    Opt-in, idempotent, and never fatal — an API that cannot write a
    bootstrap token still serves.  The sweep task is skipped in eager/test
    mode so unit tests stay deterministic (they call dispatch explicitly).
    """
    try:
        from apps.coordinator.fabric_runtime import ensure_bootstrap_enrollment_token
        path = ensure_bootstrap_enrollment_token()
        if path:
            log.info("bootstrap enrollment token available at %s", path)
    except Exception:  # pragma: no cover
        log.exception("bootstrap enrollment token could not be written")

    # First start with authentication on and no accounts would be a
    # deployment nobody can enter. Create one administrator and print its
    # password once; an operator who set FORGE_ADMIN_PASSWORD gets silence.
    try:
        from apps.coordinator import auth as auth_svc
        if auth_svc.enabled():
            generated = auth_svc.ensure_bootstrap_admin()
            if generated:
                log.warning(
                    "created the first administrator: username %r, password "
                    "%r — this is shown once. Change it after signing in.",
                    os.environ.get("FORGE_ADMIN_USERNAME", "admin"), generated)
        store.purge_expired_sessions()
    except Exception:  # pragma: no cover — never take the API down
        log.exception("authentication bootstrap failed")

    sweep_task = None
    eager = os.environ.get("FORGE_EAGER") == "1"
    disabled = os.environ.get("FORGE_DISABLE_FABRIC_SWEEP") == "1"
    if not eager and not disabled:
        sweep_task = asyncio.create_task(_fabric_sweep_loop(),
                                         name="fabric-sweep")
    try:
        yield
    finally:
        if sweep_task is not None:
            sweep_task.cancel()
            try:
                await sweep_task
            except asyncio.CancelledError:
                pass


app.router.lifespan_context = _lifespan


# --------------------------------------------------------------------- UI

class _RevalidatingStatics(StaticFiles):
    """Serve the SPA with `Cache-Control: no-cache`.

    Starlette sends ETag and Last-Modified but no Cache-Control, which leaves
    browsers free to *heuristically* cache these files and serve a stale copy
    on an ordinary reload — so a UI change could ship, be served correctly by
    the API, and still be invisible until a hard refresh. Observed exactly
    that with a newly added button.

    `no-cache` means "revalidate before reuse", not "do not store": the
    conditional request still answers 304 from the existing ETag, so this
    costs a round trip rather than a re-download.
    """

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers.setdefault("cache-control", "no-cache")
        return response


_static = os.path.join(os.path.dirname(__file__), "..", "web", "static")
if os.path.isdir(_static):
    app.mount("/", _RevalidatingStatics(directory=_static, html=True), name="web")
