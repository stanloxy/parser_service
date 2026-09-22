from app.db.session import SessionFactory
from app.db.uow import SQLAlchemyUnitOfWork
from app.services.job import JobService
from app.worker.tasks import process_job_item


def get_job_service() -> JobService:
    def uow_factory() -> SQLAlchemyUnitOfWork:
        return SQLAlchemyUnitOfWork(SessionFactory)

    return JobService(
        uow_factory=uow_factory,
        enqueue_job_item=lambda item_id: process_job_item.delay(str(item_id)),
    )
