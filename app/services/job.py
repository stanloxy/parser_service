from collections.abc import Callable
from uuid import UUID

from app.core.enums import JobItemStatus, JobStatus
from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.db.uow import AbstractUnitOfWork

from app.core.exceptions import JobNotFoundError
from app.schemas.job import (
    JobCreate,
    JobCreated,
    JobItemRead,
    JobRead,
)


class JobService:
    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
    ):
        self.uow_factory = uow_factory

    async def create_job(
        self,
        data: JobCreate,
    ) -> JobCreated:
        async with self.uow_factory() as uow:
            job = Job(
                status=JobStatus.QUEUED,
                total_items=len(data.items),
            )

            await uow.jobs.add(job)

            for item_data in data.items:
                item = JobItem(
                    job_id=job.id,
                    url=item_data.url,
                    platform=item_data.platform,
                    status=JobItemStatus.QUEUED,
                )

                await uow.job_items.add(item)

            return JobCreated(
                id=job.id,
                status=job.status,
                total_items=job.total_items,
            )

    async def get_job(
    self,
    job_id: UUID,
    ) -> JobRead:
        async with self.uow_factory() as uow:
            job = await uow.jobs.get_by_id(job_id)

            if job is None:
                raise JobNotFoundError(job_id)

            items = await uow.job_items.get_by_job_id(job_id)

            return JobRead(
                id=job.id,
                status=job.status,
                total_items=job.total_items,
                items=[
                    JobItemRead(
                        id=item.id,
                        url=item.url,
                        platform=item.platform,
                        status=item.status,
                        attempts=item.attempts,
                        error_type=item.error_type,
                        error_message=item.error_message,
                    )
                    for item in items
                ],
            )