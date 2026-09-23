from celery import Celery
from celery.signals import worker_process_init

from app.core.config import get_settings


settings = get_settings()

celery_app = Celery(
    "parser_worker",
    broker=settings.redis_url,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)

celery_app.loader.import_default_modules()


@worker_process_init.connect
def on_worker_init(**kwargs) -> None:
    from app.db.session import engine, worker_engine

    engine.sync_engine.dispose()
    worker_engine.sync_engine.dispose()
