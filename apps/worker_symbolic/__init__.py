from apps.queue_app import celery_app as celery
from apps.worker_symbolic import tasks  # noqa: F401  (register tasks)

__all__ = ["celery"]
