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
from app.schemas.parser import ParseMetrics, ParseResult


class JobService:
    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        enqueue_job_item: Callable[[str], None] | None = None,
    ) -> None:
        self.uow_factory = uow_factory
        self.enqueue_job_item = enqueue_job_item

    async def create_job(
        self,
        data: JobCreate,
    ) -> JobCreated:
        created_item_ids: list[UUID] = []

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
                created_item_ids.append(item.id)

            job_id = job.id
            job_status = job.status
            job_total = job.total_items

        if self.enqueue_job_item is not None:
            for item_id in created_item_ids:
                self.enqueue_job_item(str(item_id))

        return JobCreated(
            id=job_id,
            status=job_status,
            total_items=job_total,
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
                        result=self._map_parse_result(item)
                    )
                    for item in items
                ],
            )

    def _map_parse_result(self, item: JobItem) -> ParseResult | None:
        if item.result is None:
            return None

        return ParseResult(
            platform=item.platform,
            input_url=item.url,
            canonical_url=item.result.canonical_url,
            platform_post_id=item.result.platform_post_id,
            title=item.result.title,
            author=item.result.author,
            published_at=item.result.published_at,
            observed_at=item.result.observed_at,
            metrics=ParseMetrics(
                views=item.result.views,
                likes=item.result.likes,
                comments=item.result.comments,
                reposts=item.result.reposts,
            ),
        )