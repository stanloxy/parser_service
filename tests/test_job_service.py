from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from app.core.enums import Platform
from app.db.models.job import Job
from app.db.models.job_item import JobItem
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
