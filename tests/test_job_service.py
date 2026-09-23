from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from app.core.enums import JobItemStatus, JobStatus, Platform
from app.core.exceptions import JobNotFoundError
from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.db.models.parse_result import ParseResultModel
from app.schemas.job import JobCreate
from app.services.job import JobService


class MockUnitOfWork:
    def __init__(self, fail_on_item_add: bool = False) -> None:
        self.events: list[str] = []
        self.job_id = uuid4()
        self.item_ids = [uuid4(), uuid4()]
        self._item_id_index = 0
        self.fail_on_item_add = fail_on_item_add
        self.jobs = SimpleNamespace(add=AsyncMock(side_effect=self._add_job))
        self.job_items = SimpleNamespace(add=AsyncMock(side_effect=self._add_item))
        self.commit = AsyncMock(side_effect=self._commit)
        self.rollback = AsyncMock(side_effect=self._rollback)

    async def __aenter__(self) -> "MockUnitOfWork":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: Any,
    ) -> None:
        if exc_type is None:
            await self.commit()
        else:
            await self.rollback()

    def _add_job(self, job: Job) -> Job:
        job.id = self.job_id
        return job

    def _add_item(self, item: JobItem) -> JobItem:
        if self.fail_on_item_add:
            raise RuntimeError("Database write failed")

        item.id = self.item_ids[self._item_id_index]
        self._item_id_index += 1
        return item

    def _commit(self) -> None:
        self.events.append("commit")

    def _rollback(self) -> None:
        self.events.append("rollback")


class ReadMockUnitOfWork:
    def __init__(self, job: Job | None, items: list[JobItem]) -> None:
        self.jobs = SimpleNamespace(get_by_id=AsyncMock(return_value=job))
        self.job_items = SimpleNamespace(get_by_job_id=AsyncMock(return_value=items))
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    async def __aenter__(self) -> "ReadMockUnitOfWork":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: Any,
    ) -> None:
        if exc_type is None:
            await self.commit()
        else:
            await self.rollback()


def make_job_create() -> JobCreate:
    return JobCreate(
        items=[
            {"url": "https://youtu.be/first", "platform": Platform.YOUTUBE},
            {"url": "https://youtu.be/second", "platform": Platform.YOUTUBE},
        ]
    )


@pytest.mark.asyncio
async def test_create_job_enqueues_tasks_after_commit() -> None:
    uow = MockUnitOfWork()
    enqueue_job_item = MagicMock(
        side_effect=lambda item_id: uow.events.append(f"enqueue:{item_id}")
    )
    service = JobService(lambda: uow, enqueue_job_item)

    await service.create_job(make_job_create())

    expected_item_ids = [str(item_id) for item_id in uow.item_ids]
    assert enqueue_job_item.call_args_list == [
        ((item_id,), {}) for item_id in expected_item_ids
    ]
    assert uow.events[0] == "commit"
    assert uow.events[1:] == [f"enqueue:{item_id}" for item_id in expected_item_ids]


@pytest.mark.asyncio
async def test_create_job_without_enqueue() -> None:
    uow = MockUnitOfWork()
    service = JobService(lambda: uow)

    created_job = await service.create_job(make_job_create())

    assert created_job.id == uow.job_id
    uow.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_job_failure_does_not_enqueue() -> None:
    uow = MockUnitOfWork(fail_on_item_add=True)
    enqueue_job_item = MagicMock()
    service = JobService(lambda: uow, enqueue_job_item)

    with pytest.raises(RuntimeError, match="Database write failed"):
        await service.create_job(make_job_create())

    uow.rollback.assert_awaited_once()
    enqueue_job_item.assert_not_called()


@pytest.mark.asyncio
async def test_get_job_not_found() -> None:
    job_id = uuid4()
    uow = ReadMockUnitOfWork(job=None, items=[])
    service = JobService(lambda: uow)

    with pytest.raises(JobNotFoundError) as error:
        await service.get_job(job_id)

    assert error.value.job_id == job_id
    uow.job_items.get_by_job_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_job_without_result() -> None:
    job_id = uuid4()
    job = Job(id=job_id, status=JobStatus.QUEUED, total_items=1)
    item = JobItem(
        id=uuid4(),
        job_id=job_id,
        url="https://youtu.be/example",
        platform=Platform.YOUTUBE,
        status=JobItemStatus.QUEUED,
        attempts=0,
        error_type=None,
        error_message=None,
    )
    item.result = None
    uow = ReadMockUnitOfWork(job, [item])
    service = JobService(lambda: uow)

    response = await service.get_job(job_id)

    assert response.items[0].result is None


@pytest.mark.asyncio
async def test_get_job_with_parse_result() -> None:
    job_id = uuid4()
    item_id = uuid4()
    job = Job(id=job_id, status=JobStatus.COMPLETED, total_items=1)
    item = JobItem(
        id=item_id,
        job_id=job_id,
        url="https://youtu.be/example",
        platform=Platform.YOUTUBE,
        status=JobItemStatus.COMPLETED,
        attempts=1,
        error_type=None,
        error_message=None,
    )
    item.result = ParseResultModel(
        id=uuid4(),
        job_item_id=item_id,
        canonical_url="https://www.youtube.com/watch?v=example",
        platform_post_id="example",
        title="Example video",
        author="Example author",
        published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        observed_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        views=5000,
        likes=250,
        comments=30,
        reposts=None,
    )
    uow = ReadMockUnitOfWork(job, [item])
    service = JobService(lambda: uow)

    response = await service.get_job(job_id)

    result = response.items[0].result
    assert result is not None
    assert result.platform is Platform.YOUTUBE
    assert result.input_url == "https://youtu.be/example"
    assert result.canonical_url == "https://www.youtube.com/watch?v=example"
    assert result.metrics.views == 5000
    assert result.metrics.likes == 250
    assert result.metrics.comments == 30
    assert result.metrics.reposts is None
