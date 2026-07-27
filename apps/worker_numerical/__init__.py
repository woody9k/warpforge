"""Generic numerical-queue worker: `celery -A apps.worker_numerical -Q numerical`.
Task types come from the plugin registry (platform-split D6)."""

from apps.queue_app import celery_app as celery
from apps.queue_worker import install_registered_tasks

install_registered_tasks(celery)

__all__ = ["celery"]
