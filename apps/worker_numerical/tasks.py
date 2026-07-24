"""Numerical worker: grid evaluation and energy-condition analysis.

Consumes the `numerical` queue.  Reconstructs symbolic results from the
experiment bundle written by the symbolic worker.  Trust boundary: srepr
expressions are only ever loaded from bundles this deployment's symbolic
worker wrote (checksummed in the manifest); the API never accepts raw
expressions from clients into this path.
"""

from __future__ import annotations

import json
import logging
import platform
from types import SimpleNamespace

import sympy as sp

from apps.coordinator import runner, store
from apps.queue_app import celery_app
from forge_domain.entities import Experiment, ExperimentStatus, ValidationResult, utcnow

log = logging.getLogger("forge.worker.numerical")


def capabilities() -> dict:
    import os
    caps = {
        "cpu_architecture": platform.machine(),
        "cpu_count": os.cpu_count(),
        "gpu": None,
        "gpu_memory": None,
        "precisions": ["float64"],
        "backends": ["numpy"],
    }
    try:  # JAX/GPU detection is best-effort and honest about absence
        import jax  # type: ignore

        caps["backends"].append("jax")
        devs = [d for d in jax.devices() if d.platform == "gpu"]
        caps["gpu"] = devs[0].device_kind if devs else None
    except Exception:
        pass
    return caps


def _load_geometry_from_bundle(exp: Experiment, parsed):
    bundle = runner.experiments_dir() / exp.id
    exprs = json.loads((bundle / "expressions.json").read_text())
    n = len(parsed.coords)

    def mat(key):
        return sp.Matrix([[sp.sympify(exprs[key][i][j]) for j in range(n)] for i in range(n)])

    return SimpleNamespace(
        dim=n,
        metric=mat("metric"),
        inverse_metric=mat("inverse_metric"),
        stress_energy=mat("stress_energy"),
        warnings=[],
    )


@celery_app.task(name="forge.run_experiment_numerical", bind=True)
def run_experiment_numerical(self, experiment_json: dict) -> dict:
    exp = Experiment.model_validate(experiment_json)
    trace = {"experiment_id": exp.id, "task_id": self.request.id, "worker": self.request.hostname}
    log.info("numerical phase start", extra=trace)
    store.heartbeat_worker(self.request.hostname or "numerical-local", "numerical", capabilities())

    try:
        run = runner.prepare_run(exp)
        run.geometry = _load_geometry_from_bundle(exp, run.parsed)
        validations_file = run.bundle_dir / "validations.json"
        if validations_file.exists():
            run.validation_results = [
                ValidationResult.model_validate(v)
                for v in json.loads(validations_file.read_text())
            ]
        runner.run_numerical_phase(run)
        manifest = runner.finalize_run(run, ExperimentStatus.COMPLETED)
    except Exception as exc:
        log.error("numerical phase failed: %s", exc, extra=trace)
        exp.status = ExperimentStatus.FAILED
        exp.error = str(exc)
        exp.completed_at = utcnow()
        store.save_experiment(exp)
        raise

    store.save_results(run.computation_results, [])
    exp.status = ExperimentStatus.COMPLETED
    exp.completed_at = utcnow()
    store.save_experiment(exp)
    log.info("experiment completed", extra=trace)
    return {"status": "completed", "warnings": manifest["warnings"]}
