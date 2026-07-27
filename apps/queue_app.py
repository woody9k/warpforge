"""Celery application shared by API (producer) and workers (consumers).

Queue choice rationale (documented substitution decision): Celery + Redis was
chosen over Dramatiq/RQ because it ships routing, retries with backoff, task
time limits, and worker introspection out of the box — all requirements in
the v0.1 spec — at the cost of heavier configuration, which is contained
here.  Two queues implement the two worker types:

    symbolic   — exact tensor algebra (CPU, SymPy)
    numerical  — grid evaluation (CPU/GPU, NumPy; JAX backend is future work)

Hard time and memory limits enforce the security requirements for hostile
metric definitions.
"""

from __future__ import annotations

import os

from celery import Celery

broker = os.environ.get("REDIS_URL", "redis://localhost:6379/0")


def _plugin_route(name, args, kwargs, options, task=None, **kw):
    """Route tasks by their plugin-declared queue (platform-split D6).
    Producers and workers share this: the queue lives on the QueueTaskType,
    not in a hardcoded table here.  Unknown names fall through to Celery's
    default queue rather than being silently guessed."""
    from apps.plugins.registry import get_registry

    for _pid, task_type in get_registry().task_types():
        if task_type.name == name:
            return {"queue": task_type.queue}
    return None


celery_app = Celery("metric_forge", broker=broker, backend=broker)
celery_app.conf.update(
    task_routes=(_plugin_route,),
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_time_limit=int(os.environ.get("FORGE_TASK_TIME_LIMIT", "1800")),
    task_soft_time_limit=int(os.environ.get("FORGE_TASK_SOFT_TIME_LIMIT", "1500")),
    worker_max_memory_per_child=int(os.environ.get("FORGE_WORKER_MAX_KB", str(4 * 1024 * 1024))),
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
)
