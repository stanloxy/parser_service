from app.db.session import SessionFactory
from app.db.uow import SQLAlchemyUnitOfWork
from app.services.job import JobService


def get_job_service() -> JobService:
    def uow_factory() -> SQLAlchemyUnitOfWork:
        return SQLAlchemyUnitOfWork(SessionFactory)

    return JobService(uow_factory)