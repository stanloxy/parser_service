from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.enums import JobItemStatus, JobStatus, Platform
from app.core.exceptions import MetricUnavailableError
from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.db.models.parse_result import ParseResultModel
from app.schemas.parser import ParseMetrics, ParseResult
from app.schemas.worker import ProcessJobItemPayload
from app.services.parse import ParseService
from app.worker.processor import JobItemProcessor


class MockUnitOfWork:
    def __init__(
        self,
        item: JobItem | None,
        job: Job | None = None,
        all_items: list[JobItem] | None = None,
    ) -> None:
        self.jobs = SimpleNamespace(get_by_id=AsyncMock(return_value=job))
        self.job_items = SimpleNamespace(
            get_by_id=AsyncMock(return_value=item),
            get_by_job_id=AsyncMock(return_value=all_items or []),
        )
        self.parse_results = SimpleNamespace(add=AsyncMock())

    async def __aenter__(self) -> "MockUnitOfWork":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


def make_job_item(
    job_id: UUID | None = None,
    status: JobItemStatus = JobItemStatus.QUEUED,
) -> JobItem:
    return JobItem(
        id=uuid4(),
        job_id=job_id or uuid4(),
        url="https://youtu.be/example",
        platform=Platform.YOUTUBE,
        status=status,
        attempts=0,
    )


def make_job(job_id: UUID, status: JobStatus = JobStatus.QUEUED) -> Job:
    return Job(
        id=job_id,
        status=status,
        total_items=1,
    )


def make_parse_result() -> ParseResult:
    return ParseResult(
        platform=Platform.YOUTUBE,
        input_url="https://youtu.be/example",
        canonical_url="https://www.youtube.com/watch?v=example",
        platform_post_id="example",
        title="Example video",
        author="Example author",
        published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        observed_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        metrics=ParseMetrics(views=100, likes=None, comments=None, reposts=None),
    )


@pytest.mark.asyncio
async def test_process_job_item_success() -> None:
    item = make_job_item()
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item])
    finish_uow = MockUnitOfWork(item, job, [item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.return_value = make_parse_result()

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert item.status is JobItemStatus.COMPLETED
    assert item.attempts == 1
    assert item.started_at is not None
    assert item.finished_at is not None
    finish_uow.parse_results.add.assert_awaited_once()
    parse_result = finish_uow.parse_results.add.await_args.args[0]
    assert isinstance(parse_result, ParseResultModel)
    assert parse_result.job_item_id == item.id
    assert parse_result.views == 100
    assert parse_result.likes is None
    assert parse_result.comments is None
    assert parse_result.reposts is None
    assert job.status is JobStatus.COMPLETED
    assert job.started_at is not None
    assert job.finished_at is not None


@pytest.mark.asyncio
async def test_process_job_item_parsing_error() -> None:
    item = make_job_item()
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item])
    finish_uow = MockUnitOfWork(item, job, [item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.side_effect = MetricUnavailableError("Views unavailable")

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert item.status is JobItemStatus.FAILED
    assert item.attempts == 1
    assert item.error_type == "MetricUnavailableError"
    assert item.error_message == "Views unavailable"
    assert item.finished_at is not None
    finish_uow.parse_results.add.assert_not_awaited()
    assert job.status is JobStatus.FAILED
    assert job.started_at is not None
    assert job.finished_at is not None


@pytest.mark.asyncio
async def test_process_job_item_not_found() -> None:
    item_id = UUID("00000000-0000-0000-0000-000000000001")
    uow = MockUnitOfWork(None)
    uow_factory = MagicMock(return_value=uow)
    parse_service = MagicMock(spec=ParseService)

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item_id)

    uow.job_items.get_by_id.assert_awaited_once_with(item_id)
    uow_factory.assert_called_once_with()
    parse_service.parse.assert_not_called()


@pytest.mark.asyncio
async def test_job_status_transitions_to_running_on_first_item_start() -> None:
    item = make_job_item()
    queued_item = make_job_item(item.job_id)
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item, queued_item])
    finish_uow = MockUnitOfWork(item, job, [item, queued_item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.return_value = make_parse_result()

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert job.status is JobStatus.RUNNING
    assert job.started_at is not None
    assert job.started_at.tzinfo is timezone.utc
    assert job.finished_at is None


@pytest.mark.asyncio
async def test_job_status_all_completed() -> None:
    item = make_job_item()
    completed_item = make_job_item(item.job_id, JobItemStatus.COMPLETED)
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item, completed_item])
    finish_uow = MockUnitOfWork(item, job, [item, completed_item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.return_value = make_parse_result()

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert job.status is JobStatus.COMPLETED
    assert job.finished_at is not None
    assert job.finished_at.tzinfo is timezone.utc


@pytest.mark.asyncio
async def test_job_status_all_failed() -> None:
    item = make_job_item()
    failed_item = make_job_item(item.job_id, JobItemStatus.FAILED)
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item, failed_item])
    finish_uow = MockUnitOfWork(item, job, [item, failed_item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.side_effect = MetricUnavailableError("Views unavailable")

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert job.status is JobStatus.FAILED
    assert job.finished_at is not None
    assert job.finished_at.tzinfo is timezone.utc


@pytest.mark.asyncio
async def test_job_status_partial() -> None:
    item = make_job_item()
    failed_item = make_job_item(item.job_id, JobItemStatus.FAILED)
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item, failed_item])
    finish_uow = MockUnitOfWork(item, job, [item, failed_item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.return_value = make_parse_result()

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert job.status is JobStatus.PARTIAL
    assert job.finished_at is not None
    assert job.finished_at.tzinfo is timezone.utc


@pytest.mark.asyncio
async def test_job_status_still_running_if_items_remain() -> None:
    item = make_job_item()
    queued_item = make_job_item(item.job_id)
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item, queued_item])
    finish_uow = MockUnitOfWork(item, job, [item, queued_item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.return_value = make_parse_result()

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert job.status is JobStatus.RUNNING
    assert job.finished_at is None


def test_process_job_item_payload_validation() -> None:
    item_id = UUID("00000000-0000-0000-0000-000000000001")

    payload = ProcessJobItemPayload(job_item_id=str(item_id))

    assert payload.job_item_id == item_id

    with pytest.raises(ValidationError):
        ProcessJobItemPayload(job_item_id="not-a-uuid")
