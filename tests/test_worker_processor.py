from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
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
from app.worker import processor as processor_module
from app.worker.processor import JobItemProcessor
from tests.plan.data import ERRORS, J1, M, OBSERVED, U1, U2, Y, expected


class MockUnitOfWork:
    def __init__(
        self,
        item: JobItem | None,
        job: Job | None = None,
        all_items: list[JobItem] | None = None,
    ) -> None:
        self.jobs = SimpleNamespace(get_by_id_for_update=AsyncMock(return_value=job))
        self.job_items = SimpleNamespace(
            get_by_id=AsyncMock(return_value=item),
            get_by_job_id=AsyncMock(return_value=all_items or []),
        )
        self.parse_results = SimpleNamespace(add=AsyncMock())
        self.commit = AsyncMock()

    async def __aenter__(self) -> "MockUnitOfWork":
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        if exc_type is None:
            await self.commit()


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
async def test_b13_process_job_item_success(monkeypatch) -> None:
    finished_at = OBSERVED + timedelta(seconds=1)
    clock = Mock()
    clock.now.side_effect = [OBSERVED, finished_at]
    monkeypatch.setattr(processor_module, "datetime", clock)
    item = make_job_item(J1)
    item.id = U1
    item.url = Y
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item])
    finish_uow = MockUnitOfWork(item, job, [item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    result = ParseResult.model_validate(expected(Y))

    def parse_after_start(url, platform):
        start_uow.commit.assert_awaited_once()
        assert item.status == JobItemStatus.RUNNING and job.status == JobStatus.RUNNING
        assert item.started_at == job.started_at == OBSERVED
        assert item.attempts == 1
        assert item.finished_at is job.finished_at is None
        return result

    parse_service.parse.side_effect = parse_after_start

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    parse_service.parse.assert_called_once_with(item.url, item.platform)
    assert item.status is JobItemStatus.COMPLETED
    assert item.attempts == 1
    assert item.started_at == job.started_at == OBSERVED
    assert item.finished_at == job.finished_at == finished_at
    start_uow.jobs.get_by_id_for_update.assert_awaited_once_with(J1)
    finish_uow.jobs.get_by_id_for_update.assert_awaited_once_with(J1)
    finish_uow.commit.assert_awaited_once()
    finish_uow.parse_results.add.assert_awaited_once()
    saved = finish_uow.parse_results.add.await_args.args[0]
    assert isinstance(saved, ParseResultModel)
    assert saved.job_item_id == U1
    for field in ("canonical_url", "platform_post_id", "title", "author",
                  "published_at", "observed_at"):
        assert getattr(saved, field) == getattr(result, field)
    for field, value in result.metrics.model_dump().items():
        assert getattr(saved, field) == value
    assert job.status is JobStatus.COMPLETED


@pytest.mark.asyncio
async def test_b13_process_job_item_parsing_error() -> None:
    item = make_job_item(J1)
    item.id = U1
    item.url = M
    job = make_job(item.job_id)
    start_uow = MockUnitOfWork(item, job, [item])
    finish_uow = MockUnitOfWork(item, job, [item])
    uow_factory = MagicMock(side_effect=[start_uow, finish_uow])
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.side_effect = MetricUnavailableError(ERRORS[M][1])

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item.id)

    assert item.status is JobItemStatus.FAILED
    assert item.attempts == 1
    assert item.error_type == "MetricUnavailableError"
    assert item.error_message == ERRORS[M][1]
    assert item.finished_at is not None
    finish_uow.parse_results.add.assert_not_awaited()
    assert job.status is JobStatus.FAILED
    assert job.started_at is not None
    assert job.finished_at is not None


@pytest.mark.asyncio
async def test_b13_process_job_item_not_found(caplog) -> None:
    item_id = U2
    uow = MockUnitOfWork(None)
    uow_factory = MagicMock(return_value=uow)
    parse_service = MagicMock(spec=ParseService)

    processor = JobItemProcessor(uow_factory, parse_service)

    await processor.process(item_id)

    assert f"Job item {item_id} was not found" in caplog.messages
    uow.job_items.get_by_id.assert_awaited_once_with(item_id)
    uow_factory.assert_called_once_with()
    parse_service.parse.assert_not_called()
    uow.jobs.get_by_id_for_update.assert_not_awaited()
    uow.parse_results.add.assert_not_awaited()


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


@pytest.mark.asyncio
async def test_processor_locks_job_before_changing_item() -> None:
    item = make_job_item()
    job = make_job(item.job_id)
    start = MockUnitOfWork(item, job, [item])
    finish = MockUnitOfWork(item, job, [item])

    async def lock_at_start(job_id: UUID) -> Job:
        assert job_id == item.job_id
        assert item.status is JobItemStatus.QUEUED
        assert item.attempts == 0
        assert item.started_at is None
        return job

    async def lock_at_finish(job_id: UUID) -> Job:
        assert job_id == item.job_id
        assert item.status is JobItemStatus.RUNNING
        assert item.finished_at is None
        finish.parse_results.add.assert_not_awaited()
        return job

    start.jobs.get_by_id_for_update.side_effect = lock_at_start
    finish.jobs.get_by_id_for_update.side_effect = lock_at_finish
    parse_service = MagicMock(spec=ParseService)
    parse_service.parse.return_value = make_parse_result()
    processor = JobItemProcessor(
        MagicMock(side_effect=[start, finish]), parse_service
    )
    await processor.process(item.id)
    start.jobs.get_by_id_for_update.assert_awaited_once_with(item.job_id)
    finish.jobs.get_by_id_for_update.assert_awaited_once_with(item.job_id)


@pytest.mark.parametrize("statuses", [
    [left, right] for left in JobItemStatus for right in JobItemStatus
])
def test_determine_job_status_for_every_pair(statuses: list[JobItemStatus]) -> None:
    if JobItemStatus.QUEUED in statuses or JobItemStatus.RUNNING in statuses:
        expected = JobStatus.RUNNING
    elif set(statuses) == {JobItemStatus.COMPLETED}:
        expected = JobStatus.COMPLETED
    elif set(statuses) == {JobItemStatus.FAILED}:
        expected = JobStatus.FAILED
    else:
        expected = JobStatus.PARTIAL
    processor = JobItemProcessor(parse_service=MagicMock())
    assert processor._determine_job_status(statuses) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["start-commit", "save-result"])
async def test_database_error_is_not_treated_as_parsing_error(stage: str) -> None:
    item = make_job_item()
    job = make_job(item.job_id)
    database_error = RuntimeError("Database unavailable")

    class FailingCommitUnitOfWork(MockUnitOfWork):
        async def __aexit__(self, *args: object) -> None:
            raise database_error

    start = (
        FailingCommitUnitOfWork(item, job, [item])
        if stage == "start-commit" else MockUnitOfWork(item, job, [item])
    )
    finish = MockUnitOfWork(item, job, [item])
    finish.parse_results.add.side_effect = database_error
    factory = MagicMock(side_effect=[start, finish])
    service = MagicMock(spec=ParseService)
    service.parse.return_value = make_parse_result()

    with pytest.raises(RuntimeError, match="Database unavailable") as caught:
        await JobItemProcessor(factory, service).process(item.id)

    assert caught.value is database_error
    assert item.error_type is None
    assert factory.call_count == (1 if stage == "start-commit" else 2)
    assert service.parse.call_count == (0 if stage == "start-commit" else 1)


@pytest.mark.asyncio
async def test_item_deleted_during_parsing_does_not_crash_completion(caplog) -> None:
    item = make_job_item()
    job = make_job(item.job_id)
    start = MockUnitOfWork(item, job, [item])
    finish = MockUnitOfWork(None)
    service = MagicMock(spec=ParseService)
    service.parse.return_value = make_parse_result()

    await JobItemProcessor(
        MagicMock(side_effect=[start, finish]), service
    ).process(item.id)

    service.parse.assert_called_once()
    start.commit.assert_awaited_once()
    assert f"Job item {item.id} was not found at completion" in caplog.messages
    finish.jobs.get_by_id_for_update.assert_not_awaited()
    finish.parse_results.add.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["start", "finish"])
async def test_missing_parent_job_does_not_update_item(stage: str, caplog) -> None:
    item = make_job_item()
    start = MockUnitOfWork(
        item, None if stage == "start" else make_job(item.job_id), [item]
    )
    finish = MockUnitOfWork(item, None, [item])
    factory = MagicMock(side_effect=[start, finish])
    service = MagicMock(spec=ParseService)
    service.parse.return_value = make_parse_result()

    await JobItemProcessor(factory, service).process(item.id)

    assert item.status is (
        JobItemStatus.QUEUED if stage == "start" else JobItemStatus.RUNNING
    )
    assert item.finished_at is None
    suffix = " at completion" if stage == "finish" else ""
    assert f"Job {item.job_id} was not found{suffix}" in caplog.messages
    finish.parse_results.add.assert_not_awaited()
    assert service.parse.call_count == (0 if stage == "start" else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("both_present", [False, True])
async def test_finish_rejects_ambiguous_outcome_before_opening_transaction(
    both_present: bool,
) -> None:
    factory = MagicMock()
    processor = JobItemProcessor(factory, MagicMock(spec=ParseService))

    with pytest.raises(ValueError, match="^Provide exactly one of result or error$"):
        await processor._finish_item(
            uuid4(),
            result=make_parse_result() if both_present else None,
            error=RuntimeError("error") if both_present else None,
        )

    factory.assert_not_called()
