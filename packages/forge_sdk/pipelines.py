"""Queue task-type contract (platform-split Phase 2, decision D6).

The Celery workers are generic task executors owned by the platform:
queues, routing, retries, time/memory limits, and serialization stay core.
Plugins contribute the *task types* — a wire name, the queue it belongs on,
and the handler the worker runs.  Handlers receive the bound Celery task
(for request metadata) and the JSON payload, exactly the signature the
in-repo task bodies always had.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class QueueTaskType:
    #: Wire name, e.g. "forge.run_experiment_symbolic".  Part of the queue
    #: protocol: renaming one orphans in-flight messages.
    name: str
    #: Queue the task is routed to (workers subscribe with celery -Q).
    queue: str
    #: Handler(task, payload) — ``task`` is the bound Celery task instance.
    handler: Callable[[Any, dict], Any]
