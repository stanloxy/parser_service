"""Real PostgreSQL locks; opt in with TEST_DATABASE_URL (database ending in _test).

Apply existing Alembic migrations to an isolated test database before running.
Social-network calls are mocked; each processor uses its own real UoW/session.
"""

import asyncio
import os
from datetime import datetime, timezone
from itertools import product
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.enums import JobItemStatus, JobStatus, Platform
from app.core.exceptions import MetricUnavailableError
from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.db.uow import SQLAlchemyUnitOfWork
from app.schemas.parser import ParseMetrics, ParseResult
from app.services.parse import ParseService
from app.worker.processor import JobItemProcessor


@pytest_asyncio.fixture
async def database():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to an isolated migrated PostgreSQL database")
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql" or not (
        parsed.database or ""
    ).endswith("_test"):
        pytest.fail("Use PostgreSQL with a database name ending in _test")
    engine = create_async_engine(url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    job_ids = []

    async def seed(extra_status=None):
        job_id = uuid4()
        job_ids.append(job_id)
        ids = [uuid4(), uuid4()]
        async with factory.begin() as session:
            session.add(Job(
                id=job_id,
                status=JobStatus.QUEUED,
                total_items=2 + (extra_status is not None),
            ))
            await session.flush()
            for item_id in ids:
                session.add(JobItem(
                    id=item_id, job_id=job_id,
                    url=f"https://youtu.be/{item_id}", platform=Platform.YOUTUBE,
                    status=JobItemStatus.QUEUED, attempts=0,
                ))
            if extra_status is not None:
                session.add(JobItem(
                    id=uuid4(), job_id=job_id, url="https://youtu.be/remaining",
                    platform=Platform.YOUTUBE, status=extra_status, attempts=0,
                ))
        return job_id, ids

    try:
        yield factory, seed
    finally:
        try:
            async with factory.begin() as session:
                await session.execute(delete(Job).where(Job.id.in_(job_ids)))
        finally:
            await engine.dispose()


async def wait_for_database_lock(factory, holder_pid, waiter_pid):
    """Wait for actual PostgreSQL contention, rather than assuming a sleep suffices."""
    async with asyncio.timeout(5):
        async with factory() as session:
            while True:
                blockers = await session.scalar(
                    text("SELECT pg_blocking_pids(:pid)"), {"pid": waiter_pid}
                )
                if holder_pid in blockers:
                    return
                await asyncio.sleep(0.01)


class Contention:
    def __init__(self, factory, phase):
        self.factory = factory
        self.phase = phase
        self.first_locked = asyncio.Event()
        self.second_attempted = asyncio.Event()
        self.start_barrier = asyncio.Barrier(2)
        self.holder_pid = None
        self.waiter_pid = None
        self.observed = False

    def uow_factory(self, worker):
        coordinator = self
        phase = 0

        def create():
            nonlocal phase
            current_phase = phase
            phase += 1

            class CoordinatedUoW(SQLAlchemyUnitOfWork):
                async def __aenter__(self):
                    await super().__aenter__()
                    if current_phase == coordinator.phase:
                        original = self.jobs.get_by_id_for_update

                        async def lock(job_id):
                            # This SELECT must not autoflush premature item changes.
                            assert not self.session.dirty
                            pid = await self.session.scalar(
                                text("SELECT pg_backend_pid()")
                            )
                            if worker == 0:
                                coordinator.holder_pid = pid
                                job = await original(job_id)
                                coordinator.first_locked.set()
                                await coordinator.second_attempted.wait()
                                await wait_for_database_lock(
                                    coordinator.factory, pid, coordinator.waiter_pid
                                )
                                coordinator.observed = True
                                return job
                            await coordinator.first_locked.wait()
                            coordinator.waiter_pid = pid
                            coordinator.second_attempted.set()
                            return await original(job_id)

                        self.jobs.get_by_id_for_update = lock
                    return self

                async def __aexit__(self, exc_type, exc_value, traceback):
                    await super().__aexit__(exc_type, exc_value, traceback)
                    if current_phase == 0 and exc_type is None:
                        # Both starts must commit before either worker finishes.
                        await coordinator.start_barrier.wait()

            return CoordinatedUoW(coordinator.factory)

        return create


def parser(success):
    service = MagicMock(spec=ParseService)
    if success:
        service.parse.return_value = ParseResult(
            platform=Platform.YOUTUBE,
            input_url="https://youtu.be/example",
            canonical_url="https://www.youtube.com/watch?v=example",
            observed_at=datetime.now(timezone.utc),
            metrics=ParseMetrics(views=100),
        )
    else:
        service.parse.side_effect = MetricUnavailableError("Views unavailable")
    return service


async def run_workers(factory, ids, outcomes, phase):
    contention = Contention(factory, phase)
    tasks = [
        asyncio.create_task(
            JobItemProcessor(
                contention.uow_factory(i), parser(success)
            ).process(item_id)
        )
        for i, (item_id, success) in enumerate(zip(ids, outcomes))
    ]
    try:
        async with asyncio.timeout(10):
            await asyncio.gather(*tasks)
        assert contention.observed
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phase", [0, 1], ids=["concurrent-start", "concurrent-finish"]
)
@pytest.mark.parametrize(
    "outcomes", list(product([True, False], repeat=2)),
    ids=["success-success", "success-failure", "failure-success", "failure-failure"],
)
@pytest.mark.parametrize(
    "extra_status", [None, JobItemStatus.QUEUED, JobItemStatus.RUNNING],
    ids=["all-finished", "queued-remains", "running-remains"],
)
async def test_concurrent_workers_preserve_job_status(
    database, phase, outcomes, extra_status
):
    factory, seed = database
    job_id, ids = await seed(extra_status)
    await run_workers(factory, ids, outcomes, phase)
    if extra_status is not None:
        expected = JobStatus.RUNNING
    elif all(outcomes):
        expected = JobStatus.COMPLETED
    elif not any(outcomes):
        expected = JobStatus.FAILED
    else:
        expected = JobStatus.PARTIAL
    async with SQLAlchemyUnitOfWork(factory) as uow:
        job = await uow.jobs.get_by_id(job_id)
        items = await uow.job_items.get_by_job_id(job_id)
        assert job.status is expected
        assert job.started_at is not None
        assert (job.finished_at is None) == (extra_status is not None)
        processed = {item.id: item for item in items}
        for item_id, success in zip(ids, outcomes):
            item = processed[item_id]
            assert item.status is (
                JobItemStatus.COMPLETED if success else JobItemStatus.FAILED
            )
            assert item.attempts == 1
            assert item.started_at is not None
            assert item.finished_at is not None
            assert (item.result is not None) == success
            if success:
                assert item.result.views == 100
                assert item.error_type is None
            else:
                assert item.error_type == "MetricUnavailableError"
        starts = [processed[item_id].started_at for item_id in ids]
        assert min(starts) <= job.started_at <= max(starts)
        for item in items:
            if item.id not in ids:
                assert item.status is extra_status
                assert item.attempts == 0
                assert item.finished_at is None
                assert item.result is None


@pytest.mark.asyncio
@pytest.mark.parametrize("outcomes", list(product([True, False], repeat=2)))
async def test_unlocked_control_reproduces_stuck_running(database, outcomes):
    """Negative control: reproduce the original bug with locks disabled in test UoWs."""
    factory, seed = database
    job_id, ids = await seed()
    starts = asyncio.Barrier(2)
    finishes = asyncio.Barrier(2)

    def unlocked_factory():
        phase = 0

        def create():
            nonlocal phase
            current_phase = phase
            phase += 1

            class UnlockedUoW(SQLAlchemyUnitOfWork):
                async def __aenter__(self):
                    await super().__aenter__()
                    self.jobs.get_by_id_for_update = self.jobs.get_by_id
                    if current_phase == 1:
                        original = self.job_items.get_by_job_id

                        async def read_before_other_commit(job_id):
                            items = await original(job_id)
                            # Both snapshots see the other item still running.
                            await finishes.wait()
                            return items

                        self.job_items.get_by_job_id = read_before_other_commit
                    return self

                async def __aexit__(self, exc_type, exc_value, traceback):
                    await super().__aexit__(exc_type, exc_value, traceback)
                    if current_phase == 0 and exc_type is None:
                        await starts.wait()

            return UnlockedUoW(factory)

        return create

    tasks = [
        asyncio.create_task(
            JobItemProcessor(unlocked_factory(), parser(success)).process(item_id)
        )
        for item_id, success in zip(ids, outcomes)
    ]
    try:
        async with asyncio.timeout(10):
            await asyncio.gather(*tasks)
        async with SQLAlchemyUnitOfWork(factory) as uow:
            job = await uow.jobs.get_by_id(job_id)
            items = await uow.job_items.get_by_job_id(job_id)
            assert job.status is JobStatus.RUNNING
            assert job.finished_at is None
            assert all(item.status in {
                JobItemStatus.COMPLETED, JobItemStatus.FAILED
            } for item in items)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("rollback", [False, True], ids=["commit", "rollback"])
async def test_job_lock_is_released_when_uow_exits(database, rollback):
    factory, seed = database
    job_id, _ = await seed()
    holder = SQLAlchemyUnitOfWork(factory)
    await holder.__aenter__()
    task = None
    try:
        job = await holder.jobs.get_by_id_for_update(job_id)
        holder_pid = await holder.session.scalar(
            text("SELECT pg_backend_pid()")
        )
        job.status = JobStatus.RUNNING
        # Ensure rollback is tested against an actual UPDATE, not just dirty ORM state.
        await holder.session.flush()
        waiter_started = asyncio.Event()
        waiter_pid = None

        async def wait_for_job():
            nonlocal waiter_pid
            async with SQLAlchemyUnitOfWork(factory) as waiter:
                waiter_pid = await waiter.session.scalar(
                    text("SELECT pg_backend_pid()")
                )
                waiter_started.set()
                locked = await waiter.jobs.get_by_id_for_update(job_id)
                return locked.status

        task = asyncio.create_task(wait_for_job())
        async with asyncio.timeout(5):
            await waiter_started.wait()
        await wait_for_database_lock(factory, holder_pid, waiter_pid)
        error = RuntimeError("force rollback") if rollback else None
        await holder.__aexit__(type(error) if error else None, error, None)
        async with asyncio.timeout(5):
            status = await task
        assert status is (JobStatus.QUEUED if rollback else JobStatus.RUNNING)
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if holder.session is not None:
            await holder.__aexit__(RuntimeError, RuntimeError("cleanup"), None)


@pytest.mark.asyncio
async def test_lock_on_one_job_does_not_block_another_job(database):
    factory, seed = database
    first_id, _ = await seed()
    second_id, _ = await seed()
    async with SQLAlchemyUnitOfWork(factory) as first:
        await first.jobs.get_by_id_for_update(first_id)
        async with asyncio.timeout(5):
            async with SQLAlchemyUnitOfWork(factory) as second:
                job = await second.jobs.get_by_id_for_update(second_id)
                assert job.id == second_id
