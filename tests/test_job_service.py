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
from tests.plan.data import E, ERRORS, J1, J2, T, U1, U2, U3, Y, batch, expected


class MockUnitOfWork:
    def __init__(self, fail_on_item_add: bool = False) -> None:
        self.events: list[str] = []
        self.job_id = J1
        self.item_ids = [U1, U2, U3]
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
        self.events.append("add_job")
        job.id = self.job_id
        return job

    def _add_item(self, item: JobItem) -> JobItem:
        self.events.append(f"add_item:{item.url}")
        if self.fail_on_item_add and self._item_id_index == 1:
            raise RuntimeError("write")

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


@pytest.mark.asyncio
@pytest.mark.parametrize(("urls", "enqueue"), [
    pytest.param((Y, T), True, id="B08-publish"),
    pytest.param((Y, T), False, id="B08-no-publisher"),
    pytest.param((Y, Y, T), True, id="B15-duplicate"),
    pytest.param((Y,), True, id="B15-single"),
])
async def test_create_job_records_every_row_before_enqueue(urls, enqueue) -> None:
    uow = MockUnitOfWork()
    publish = MagicMock(side_effect=lambda item_id: uow.events.append(f"enqueue:{item_id}"))
    service = JobService(lambda: uow, publish if enqueue else None)

    created = await service.create_job(JobCreate.model_validate(batch(*urls)))

    assert (created.id, created.status, created.total_items) == (J1, JobStatus.QUEUED, len(urls))
    job = uow.jobs.add.await_args.args[0]
    assert (job.id, job.status, job.total_items) == (J1, JobStatus.QUEUED, len(urls))
    items = [invocation.args[0] for invocation in uow.job_items.add.await_args_list]
    ids = uow.item_ids[:len(urls)]
    assert [(i.id, i.job_id, i.url, i.status, i.platform) for i in items] == [
        (item_id, J1, url, JobItemStatus.QUEUED, spec["platform"])
        for item_id, url, spec in zip(ids, urls, batch(*urls)["items"])
    ]
    expected_enqueue = [f"enqueue:{item_id}" for item_id in ids] if enqueue else []
    assert uow.events == ["add_job", *(f"add_item:{url}" for url in urls),
                          "commit", *expected_enqueue]
    assert publish.call_count == len(expected_enqueue)


@pytest.mark.asyncio
async def test_b08_second_add_failure_does_not_enqueue() -> None:
    uow = MockUnitOfWork(fail_on_item_add=True)
    publish = MagicMock()
    service = JobService(lambda: uow, publish)

    with pytest.raises(RuntimeError, match="^write$"):
        await service.create_job(JobCreate.model_validate(batch(Y, T)))

    assert uow.events == ["add_job", f"add_item:{Y}", f"add_item:{T}", "rollback"]
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_b09_get_job_not_found() -> None:
    job_id = J2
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


@pytest.mark.asyncio
async def test_b09_read_partial_job() -> None:
    job = Job(id=J1, status=JobStatus.PARTIAL, total_items=2)
    successful = JobItem(id=U1, job_id=J1, url=T, platform=Platform.TIKTOK,
                         status=JobItemStatus.COMPLETED, attempts=1)
    failed = JobItem(id=U2, job_id=J1, url=E, platform=Platform.TIKTOK,
                     status=JobItemStatus.FAILED, attempts=1,
                     error_type=ERRORS[E][0], error_message=ERRORS[E][1])
    normalized = expected(T)
    columns = ("canonical_url", "platform_post_id", "title", "author", "published_at",
               "observed_at")
    successful.result = ParseResultModel(
        job_item_id=U1, **{field: normalized[field] for field in columns},
        **normalized["metrics"],
    )
    uow = ReadMockUnitOfWork(job, [successful, failed])
    result = await JobService(lambda: uow).get_job(J1)
    assert result.model_dump() == {
        "id": J1, "status": "partial", "total_items": 2,
        "items": [
            dict(id=U1, url=T, platform="tiktok", status="completed", attempts=1,
                 error_type=None, error_message=None, result=normalized),
            dict(id=U2, url=E, platform="tiktok", status="failed", attempts=1,
                 error_type=ERRORS[E][0], error_message=ERRORS[E][1], result=None),
        ],
    }
    uow.jobs.get_by_id.assert_awaited_once_with(J1)
    uow.job_items.get_by_job_id.assert_awaited_once_with(J1)
