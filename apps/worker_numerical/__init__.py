from apps.queue_app import celery_app as celery
from apps.worker_numerical import tasks  # noqa: F401  (register tasks)

__all__ = ["celery"]
