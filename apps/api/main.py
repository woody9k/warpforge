"""Metric Forge HTTP API (v1).

Long-running computation always goes through the worker queue; API handlers
only validate, persist, enqueue, and read.  Set FORGE_EAGER=1 to execute
experiments synchronously in-process (used for tests and no-Redis dev runs —
an explicit mode, never a silent fallback).
"""

from __future__ import annotations

import json
import logging
import os
import uuid

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from apps.coordinator import runner, store
from forge_domain.entities import (
    EnergyConditionConfig, Experiment, ExperimentStatus, GridSpec, SolverBackend,
)
from forge_metrics import builtin_metrics, load_metric_definition, load_metric_file
from forge_metrics.loader import MetricLoadError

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


# ------------------------------------------------------------------ metrics

@app.get("/api/v1/metrics")
def get_metrics() -> list[dict]:
    out = []
    for name, path in builtin_metrics().items():
        try:
            pm = load_metric_file(path)
            d = pm.definition
            out.append({
                "name": d.name, "version": d.version, "hash": d.hash,
                "description": d.description, "coordinates": d.coordinates,
                "coordinate_system": d.coordinate_system,
                "signature": d.signature, "units_mode": d.units_mode.value,
                "parameters": {k: v.model_dump() for k, v in d.parameters.items()},
                "default_grid": d.default_grid.model_dump() if d.default_grid else None,
                "source_citation": d.source_citation,
                "validation_suite_available": name in ("minkowski", "schwarzschild",
                                                       "alcubierre", "natario"),
            })
        except MetricLoadError as exc:
            out.append({"name": name, "error": str(exc)})
    return out


@app.get("/api/v1/metrics/{name}")
def get_metric(name: str) -> dict:
    path = builtin_metrics().get(name)
    if path is None:
        raise HTTPException(404, f"unknown metric {name!r}")
    pm = load_metric_file(path)
    d = pm.definition.model_dump(mode="json")
    d["parsed_components"] = {
        f"g_{i}{j}": str(pm.matrix[i, j])
        for i in range(pm.definition.dimensions)
        for j in range(i, pm.definition.dimensions)
    }
    return d


@app.post("/api/v1/metrics/validate")
def validate_metric_definition(raw: dict) -> dict:
    """Dry-run schema + parser validation of an uploaded definition.
    v0.1 does not persist uploaded metrics into the trusted library."""
    try:
        pm = load_metric_definition(raw)
    except MetricLoadError as exc:
        return {"valid": False, "error": str(exc)}
    return {"valid": True, "hash": pm.definition.hash,
            "parsed_components": {f"g_{i}{j}": str(pm.matrix[i, j])
                                  for i in range(pm.definition.dimensions)
                                  for j in range(i, pm.definition.dimensions)}}


# -------------------------------------------------------------- experiments

class ExperimentRequest(BaseModel):
    metric_name: str
    parameter_values: dict[str, float] = Field(default_factory=dict)
    grid: GridSpec | None = None
    energy_conditions: EnergyConditionConfig | None = None
    solver_backend: SolverBackend = SolverBackend.SYMPY
    random_seed: int = 0


@app.post("/api/v1/experiments", status_code=202)
def create_experiment(req: ExperimentRequest) -> dict:
    path = builtin_metrics().get(req.metric_name)
    if path is None:
        raise HTTPException(404, f"unknown metric {req.metric_name!r}")
    pm = load_metric_file(path)
    unknown = set(req.parameter_values) - set(pm.definition.parameters)
    if unknown:
        raise HTTPException(422, f"unknown parameters: {sorted(unknown)}")

    exp = Experiment(
        metric_name=req.metric_name,
        metric_version=pm.definition.version,
        metric_hash=pm.definition.hash,
        parameter_values=req.parameter_values,
        grid=req.grid,
        energy_conditions=req.energy_conditions,
        solver_backend=req.solver_backend,
        random_seed=req.random_seed,
        status=ExperimentStatus.QUEUED,
    )
    store.save_experiment(exp)

    if EAGER:
        run, manifest = runner.execute_experiment(exp)
        store.save_experiment(exp)
        store.save_results(run.computation_results, run.validation_results)
    else:
        from apps.queue_app import celery_app
        celery_app.send_task("forge.run_experiment_symbolic",
                             args=[exp.model_dump(mode="json")])
    return {"id": exp.id, "status": exp.status.value, "spec_hash": exp.spec_hash()}


@app.get("/api/v1/experiments")
def get_experiments(limit: int = 100) -> list[dict]:
    return store.list_experiments(limit=min(limit, 500))


@app.get("/api/v1/experiments/{experiment_id}")
def get_experiment(experiment_id: str) -> dict:
    exp = store.load_experiment(experiment_id)
    if exp is None:
        raise HTTPException(404, "experiment not found")
    return exp.model_dump(mode="json")


@app.post("/api/v1/experiments/{experiment_id}/cancel")
def cancel_experiment(experiment_id: str) -> dict:
    exp = store.load_experiment(experiment_id)
    if exp is None:
        raise HTTPException(404, "experiment not found")
    if exp.status in (ExperimentStatus.COMPLETED, ExperimentStatus.FAILED):
        raise HTTPException(409, f"experiment already {exp.status.value}")
    store.update_status(experiment_id, ExperimentStatus.CANCELLED)
    return {"id": experiment_id, "status": "cancelled",
            "note": "queued task will be skipped; running tasks stop at next phase boundary"}


@app.post("/api/v1/experiments/{experiment_id}/rerun", status_code=202)
def rerun_experiment(experiment_id: str) -> dict:
    old = store.load_experiment(experiment_id)
    if old is None:
        raise HTTPException(404, "experiment not found")
    new = Experiment(**{**old.model_dump(exclude={"id", "status", "created_at",
                                                  "started_at", "completed_at", "error"})})
    new.status = ExperimentStatus.QUEUED
    store.save_experiment(new)
    if EAGER:
        run, _ = runner.execute_experiment(new)
        store.save_experiment(new)
        store.save_results(run.computation_results, run.validation_results)
    else:
        from apps.queue_app import celery_app
        celery_app.send_task("forge.run_experiment_symbolic",
                             args=[new.model_dump(mode="json")])
    return {"id": new.id, "rerun_of": experiment_id,
            "same_spec": new.spec_hash() == old.spec_hash()}


# ------------------------------------------------------------------ results

@app.get("/api/v1/experiments/{experiment_id}/results")
def get_results(experiment_id: str) -> list[dict]:
    return store.experiment_results(experiment_id)


@app.get("/api/v1/experiments/{experiment_id}/validations")
def get_validations(experiment_id: str) -> list[dict]:
    return store.experiment_validations(experiment_id)


@app.get("/api/v1/experiments/{experiment_id}/visualizations")
def get_visualizations(experiment_id: str) -> dict:
    """Heatmap-ready data: 2-D energy-density slice with axes and metadata."""
    bundle = runner.experiments_dir() / experiment_id
    manifest_path = bundle / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, "no results bundle for this experiment")
    manifest = json.loads(manifest_path.read_text())
    out = {"experiment": manifest["experiment"], "warnings": manifest["warnings"],
           "fields": {}, "energy_conditions": None}
    ec_path = bundle / "energy_conditions.json"
    if ec_path.exists():
        out["energy_conditions"] = json.loads(ec_path.read_text())
    ed = bundle / "arrays" / "energy_density.npz"
    grid = bundle / "arrays" / "grid.npz"
    if ed.exists() and grid.exists():
        with np.load(ed) as z, np.load(grid) as gz:
            rho = z["eulerian_energy_density"]
            axes = {k.removeprefix("axis_"): gz[k].tolist()
                    for k in gz.files if k.startswith("axis_")}
        if rho.ndim == 2:
            out["fields"]["eulerian_energy_density"] = {
                "values": np.where(np.isfinite(rho), rho, None).tolist(),
                "axes": axes,
                "units": "geometrized energy density (G=c=1)",
                "solver_backend": manifest["experiment"]["solver_backend"],
                "parameter_values": manifest["experiment"]["parameter_values"],
                "resolution": list(rho.shape),
            }
    return out


@app.get("/api/v1/experiments/{experiment_id}/export")
def export_experiment(experiment_id: str) -> FileResponse:
    try:
        zip_path = runner.export_bundle_zip(experiment_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(zip_path, filename=zip_path.name, media_type="application/zip")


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
        store.list_experiments(limit=1)
        checks["database"] = True
    except Exception as exc:
        checks["database_error"] = str(exc)
    try:
        # experiments_dir() creates the directory, so it can raise on an
        # unwritable or misconfigured EXPERIMENTS_DIR. Outside this guard that
        # turned the health endpoint into a 500 — exactly the failure mode a
        # health check exists to report rather than reproduce.
        checks["experiments_dir"] = runner.experiments_dir().is_dir()
    except Exception as exc:
        checks["experiments_dir_error"] = str(exc)
    ok = checks["database"] and checks["experiments_dir"]
    sage: dict = {"provider": os.environ.get("FORGE_SAGE_PROVIDER", "mock")}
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
            "eager_mode": EAGER, "sage": sage, "version": "0.4.0"}


# ------------------------------------------------------------- matter forge

from apps.api.matter import router as matter_router  # noqa: E402

app.include_router(matter_router)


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
    """Register the coordinator host and start the fabric scheduling sweep.

    Local-host registration is idempotent; failure is loud but must not
    block the API.  The sweep task is skipped in eager/test mode so unit
    tests stay deterministic (they call dispatch explicitly).
    """
    if os.environ.get("FORGE_DISABLE_LOCAL_WORKER") != "1":
        try:
            from apps.coordinator.fabric_runtime import register_local_host
            register_local_host()
        except Exception:  # pragma: no cover
            log.exception("local worker registration failed")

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
