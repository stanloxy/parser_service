import logging
from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID

from app.core.enums import JobItemStatus
from app.db.models.parse_result import ParseResultModel
from app.db.session import SessionFactory
from app.db.uow import AbstractUnitOfWork, SQLAlchemyUnitOfWork
from app.services.parse import ParseService


logger = logging.getLogger(__name__)


class JobItemProcessor:
    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork] | None = None,
        parse_service: ParseService | None = None,
    ) -> None:
        self.uow_factory = uow_factory or (
            lambda: SQLAlchemyUnitOfWork(SessionFactory)
        )
        self.parse_service = parse_service or ParseService()

    async def process(self, item_id: UUID) -> None:
        async with self.uow_factory() as uow:
            item = await uow.job_items.get_by_id(item_id)

            if item is None:
                logger.error("Job item %s was not found", item_id)
                return

            item.status = JobItemStatus.RUNNING
            item.attempts += 1
            item.started_at = datetime.now(timezone.utc)

        try:
            result = self.parse_service.parse(item.url, item.platform)
            error = None
        except Exception as exc:
            result = None
            error = exc

        async with self.uow_factory() as uow:
            item = await uow.job_items.get_by_id(item_id)
            item.finished_at = datetime.now(timezone.utc)

            if error is None and result is not None:
                item.status = JobItemStatus.COMPLETED
                parse_result = ParseResultModel(
                    job_item_id=item.id,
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
                await uow.parse_results.add(parse_result)
            else:
                item.status = JobItemStatus.FAILED
                item.error_type = type(error).__name__
                item.error_message = str(error)
