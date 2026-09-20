import asyncio

from app.worker.celery_app import celery_app
from app.schemas.worker import ProcessJobItemPayload
from app.worker.processor import JobItemProcessor


@celery_app.task(name="process_job_item")
def process_job_item(job_item_id: str) -> None:
    payload = ProcessJobItemPayload(job_item_id=job_item_id)
    processor = JobItemProcessor()

    asyncio.run(processor.process(payload.job_item_id))
