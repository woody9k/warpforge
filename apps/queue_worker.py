"""Generic queue-worker bootstrap (platform-split Phase 2, decision D6).

The Celery workers are platform infrastructure; plugins supply the task
types.  ``install_registered_tasks`` asks the process-wide plugin registry
for every contributed QueueTaskType and registers it with the Celery app
under its wire name.  Workers stay differentiated only by the queue they
subscribe to (``celery -Q symbolic`` / ``-Q numerical``); a worker that has
a task registered but never sees its queue simply never runs it.
"""

from __future__ import annotations

import logging

log = logging.getLogger("forge.queue_worker")


def install_registered_tasks(celery_app) -> list[str]:
    """Register every plugin-contributed task type on ``celery_app``.
    Returns the installed wire names (idempotent per app)."""
    from apps.plugins.registry import get_registry

    installed = []
    for pid, task_type in get_registry().task_types():
        if task_type.name in celery_app.tasks:
            installed.append(task_type.name)
            continue

        def _make(handler):
            def _task(self, payload: dict):
                return handler(self, payload)
            return _task

        celery_app.task(name=task_type.name, bind=True)(_make(task_type.handler))
        installed.append(task_type.name)
        log.info("registered queue task %s (queue=%s, plugin=%s)",
                 task_type.name, task_type.queue, pid)
    return installed
