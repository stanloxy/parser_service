import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from app.core.enums import JobItemStatus, JobStatus, Platform
from app.db.models.parse_result import ParseResultModel
from app.db.models.job import Job
from app.db.session import WorkerSessionFactory
from app.db.uow import AbstractUnitOfWork, SQLAlchemyUnitOfWork
from app.schemas.parser import ParseResult
from app.services.parse import ParseService


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ParseContext:
    url: str
    platform: Platform


class JobItemProcessor:
    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork] | None = None,
        parse_service: ParseService | None = None,
    ) -> None:
        self.uow_factory = uow_factory or (
            lambda: SQLAlchemyUnitOfWork(WorkerSessionFactory)
        )
        self.parse_service = parse_service or ParseService()

    def _determine_job_status(self, statuses: list[JobItemStatus]) -> JobStatus:
        if any(
            status in {JobItemStatus.QUEUED, JobItemStatus.RUNNING}
            for status in statuses
        ):
            return JobStatus.RUNNING

        if all(status is JobItemStatus.COMPLETED for status in statuses):
            return JobStatus.COMPLETED

        if all(status is JobItemStatus.FAILED for status in statuses):
            return JobStatus.FAILED

        return JobStatus.PARTIAL

    async def _start_item(self, item_id: UUID) -> ParseContext | None:
        async with self.uow_factory() as uow:
            item = await uow.job_items.get_by_id(item_id)
            if item is None:
                logger.error("Job item %s was not found", item_id)
                return None

            job = await uow.jobs.get_by_id_for_update(item.job_id)
            if job is None:
                logger.error("Job %s was not found", item.job_id)
                return None

            now = datetime.now(timezone.utc)
            item.status = JobItemStatus.RUNNING
            item.attempts += 1
            item.started_at = now
            if job.started_at is None:
                job.started_at = now
            if job.status is JobStatus.QUEUED:
                job.status = JobStatus.RUNNING

            context = ParseContext(url=item.url, platform=item.platform)

        return context

    def _parse_item(self, context: ParseContext) -> ParseResult:
        return self.parse_service.parse(context.url, context.platform)

    @staticmethod
    def _build_parse_result(item_id: UUID, result: ParseResult) -> ParseResultModel:
        return ParseResultModel(
            job_item_id=item_id,
            canonical_url=result.canonical_url,
            platform_post_id=result.platform_post_id,
            title=result.title,
            author=result.author,
            published_at=result.published_at,
            views=result.metrics.views,
            likes=result.metrics.likes,
            comments=result.metrics.comments,
            reposts=result.metrics.reposts,
            observed_at=result.observed_at,
        )

    async def _refresh_job_status(
        self, uow: AbstractUnitOfWork, job: Job, finished_at: datetime
    ) -> None:
        """Recalculate within the caller's transaction, with Job already locked."""
        items = await uow.job_items.get_by_job_id(job.id)
        job.status = self._determine_job_status([item.status for item in items])
        if job.status in {
            JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.PARTIAL
        }:
            job.finished_at = finished_at

    async def _finish_item(
        self,
        item_id: UUID,
        *,
        result: ParseResult | None = None,
        error: Exception | None = None,
    ) -> None:
        if (result is None) == (error is None):
            raise ValueError("Provide exactly one of result or error")

        async with self.uow_factory() as uow:
            item = await uow.job_items.get_by_id(item_id)
            if item is None:
                logger.error("Job item %s was not found at completion", item_id)
                return

            job = await uow.jobs.get_by_id_for_update(item.job_id)
            if job is None:
                logger.error("Job %s was not found at completion", item.job_id)
                return

            now = datetime.now(timezone.utc)
            item.finished_at = now
            if result is not None:
                item.status = JobItemStatus.COMPLETED
                await uow.parse_results.add(self._build_parse_result(item.id, result))
            else:
                item.status = JobItemStatus.FAILED
                item.error_type = type(error).__name__
                item.error_message = str(error)

            await self._refresh_job_status(uow, job, now)

    async def process(self, item_id: UUID) -> None:
        context = await self._start_item(item_id)
        if context is None:
            return

        try:
            result = self._parse_item(context)
        except Exception as error:
            await self._finish_item(item_id, error=error)
        else:
            await self._finish_item(item_id, result=result)
