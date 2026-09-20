from celery import Celery

from app.core.config import get_settings


settings = get_settings()

celery_app = Celery(
    "parser_worker",
    broker=settings.redis_url,
    include=[],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)


@celery_app.task
def debug_ping() -> str:
    print(">>> Worker received debug_ping task! <<<")
    return "pong"
