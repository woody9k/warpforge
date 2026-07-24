"""Symbolic worker: exact tensor algebra and known-answer validation.

Consumes the `symbolic` queue.  On success, chains the numerical phase onto
the `numerical` queue when the experiment requests a grid.  All state flows
through the database and the experiment bundle on the shared volume — workers
exchange no in-memory objects, so additional workers can join freely.
"""

from __future__ import annotations

import logging
import platform

from apps.coordinator import runner, store
from apps.queue_app import celery_app
from forge_domain.entities import Experiment, ExperimentStatus, utcnow

log = logging.getLogger("forge.worker.symbolic")


def capabilities() -> dict:
    import os
    return {
        "cpu_architecture": platform.machine(),
        "cpu_count": os.cpu_count(),
        "gpu": None,
        "precisions": ["exact"],
        "backends": ["sympy"],
    }


@celery_app.task(name="forge.run_experiment_symbolic", bind=True)
def run_experiment_symbolic(self, experiment_json: dict) -> dict:
    exp = Experiment.model_validate(experiment_json)
    trace = {"experiment_id": exp.id, "task_id": self.request.id, "worker": self.request.hostname}
    log.info("symbolic phase start", extra=trace)
    store.heartbeat_worker(self.request.hostname or "symbolic-local", "symbolic", capabilities())

    exp.started_at = utcnow()
    exp.status = ExperimentStatus.RUNNING
    store.save_experiment(exp)
    try:
        run = runner.prepare_run(exp)
        runner.run_symbolic_phase(run)
    except Exception as exc:
        log.error("symbolic phase failed: %s", exc, extra=trace)
        exp.status = ExperimentStatus.FAILED
        exp.error = str(exc)
        exp.completed_at = utcnow()
        store.save_experiment(exp)
        raise

    store.save_results(run.computation_results, run.validation_results)

    if exp.grid is not None:
        # hand off to the numerical queue; it re-reads everything from the bundle
        store.save_experiment(exp)
        celery_app.send_task("forge.run_experiment_numerical",
                             args=[exp.model_dump(mode="json")])
        log.info("symbolic phase done; numerical phase queued", extra=trace)
    else:
        manifest = runner.finalize_run(run, ExperimentStatus.COMPLETED)
        store.save_experiment(exp)
        log.info("experiment completed (symbolic only)", extra=trace)
        return manifest
    return {"chained": True}
