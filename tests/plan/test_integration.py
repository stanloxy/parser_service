import asyncio
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID

import asyncpg
import httpx
import pytest
import yt_dlp
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.api.dependencies import services
from app.core.enums import JobItemStatus, JobStatus, Platform
from app.core.exceptions import ParsingError
from app.db.models.job import Job
from app.db.models.job_item import JobItem
from app.main import app
from app.parsers import instagram
from app.schemas.job import JobCreate
from app.schemas.parser import ParseResult
from app.services.job import JobService
from app.services.parse import ParseService
from app.worker.processor import JobItemProcessor
from app.worker.tasks import process_job_item
from tests.plan.data import E, ERRORS, G, J1, J2, M, T, U1, U2, Y, batch, expected, request
from tests.plan.runtime import install_doubles
from tests.plan.stand import until

pytestmark = pytest.mark.asyncio


def service():
    return services.get_job_service()


async def submit(*urls, job_service=None):
    target = job_service if job_service is not None else service()
    return await target.create_job(JobCreate.model_validate(batch(*urls)))


def item_model(job_id, item_id, url):
    return JobItem(id=item_id, job_id=job_id, url=url, platform=Platform(request(url)["platform"]),
                   status=JobItemStatus.QUEUED, attempts=0)


async def seed(stand, job_id, *items):
    async with stand.uow() as uow:
        await uow.jobs.add(Job(id=job_id, total_items=len(items), status=JobStatus.QUEUED))
        for item_id, url in items:
            await uow.job_items.add(item_model(job_id, item_id, url))


def check_results(job, items, status, *urls, title=None):
    assert job.status == status
    assert job.total_items == len(urls)
    assert job.created_at <= job.started_at <= job.finished_at
    assert Counter(item.url for item in items) == Counter(urls)
    assert len({item.id for item in items}) == len(items)
    for item in items:
        assert item.job_id == job.id
        assert item.attempts == 1
        assert item.created_at <= item.started_at <= item.finished_at <= job.finished_at
        assert item.platform == request(item.url)["platform"]
        if item.url in ERRORS:
            assert item.status == "failed"
            assert (item.error_type, item.error_message) == ERRORS[item.url]
            assert item.result is None
        else:
            assert item.status == "completed"
            assert item.error_type is item.error_message is None
            result = item.result
            assert result.job_item_id == item.id
            assert item.started_at <= result.observed_at <= item.finished_at
            wanted = expected(item.url, result.observed_at)
            if title and item.url == Y:
                wanted["title"] = title
            for field in ("canonical_url", "platform_post_id", "title", "author",
                          "published_at", "observed_at"):
                assert getattr(result, field) == wanted[field]
            assert {k: getattr(result, k) for k in wanted["metrics"]} == wanted["metrics"]


@pytest.fixture
def library_doubles(stand, monkeypatch):
    monkeypatch.setattr(yt_dlp, "YoutubeDL", yt_dlp.YoutubeDL)
    monkeypatch.setattr(instagram, "Client", instagram.Client)
    return install_doubles(stand.control)


async def test_i01_api_service_post_commit_and_read(stand, monkeypatch):

    snapshots = []
    # The publisher is synchronous. Read through an independent asyncpg connection
    # on a different loop while the service is still in the publish callback.
    dsn = make_url(stand.env["DATABASE_URL"]).set(drivername="postgresql")
    ssl = dsn.query.get("ssl")
    if ssl:
        dsn = dsn.difference_update_query(["ssl"]).update_query_dict({"sslmode": ssl})
    arrival = []

    def publish(item_id):
        def read():
            async def probe():
                conn = await asyncpg.connect(dsn.render_as_string(hide_password=False))
                try:
                    return await conn.fetch(
                        "SELECT j.id AS job, j.status AS job_status, j.total_items, i.* "
                        "FROM jobs j JOIN job_items i ON i.job_id=j.id"
                    )
                finally:
                    await conn.close()
            return asyncio.run(probe())

        with ThreadPoolExecutor(max_workers=1) as executor:
            snapshots.append(executor.submit(read).result(timeout=10))
        arrival.append(item_id)

    actual = JobService(stand.uow, publish)
    get_job = Mock(wraps=actual.get_job)

    async def get_with_trace(job_id):
        data = await get_job(job_id)
        get_with_trace.result = data
        return data

    monkeypatch.setattr(actual, "get_job", get_with_trace)
    monkeypatch.setitem(app.dependency_overrides, services.get_job_service, lambda: actual)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        post = await client.post("/v1/jobs", json=batch(Y, T))
        job_id = UUID(post.json()["id"])
        await client.get(f"/v1/jobs/{job_id}")

    assert len(snapshots) == len(arrival) == 2
    (stand.path / "publish-snapshots.json").write_text(json.dumps(
        [[dict(row) for row in rows] for rows in snapshots], default=str,
    ))
    for rows in snapshots:
        assert {str(row["id"]) for row in rows} == set(arrival)
        assert {(row["url"], row["platform"]) for row in rows} == {
            (Y, "youtube"), (T, "tiktok"),
        }
        assert all(row["job"] == row["job_id"] == job_id and row["total_items"] == 2
                   and row["job_status"] == row["status"] == "queued"
                   and row["attempts"] == 0 for row in rows)
    get_job.assert_called_once_with(job_id)
    assert {str(i.id) for i in get_with_trace.result.items} == set(arrival)
    assert all(i.result is None for i in get_with_trace.result.items)


async def test_i02_b11_real_commit_and_rollback(stand):
    async with stand.uow() as uow:
        await uow.jobs.add(Job(id=J1, total_items=1))
        await uow.job_items.add(item_model(J1, U1, Y))
        assert await stand.snapshot(J1) == (None, [])
    async with stand.uow() as uow:
        assert (await uow.jobs.get_by_id(J1)).id == J1
        items = await uow.job_items.get_by_job_id(J1)
        assert [(i.id, i.job_id, i.result) for i in items] == [(U1, J1, None)]

    with pytest.raises(ValueError, match="rollback probe"):
        async with stand.uow() as uow:
            await uow.jobs.add(Job(id=J2, total_items=1))
            await uow.job_items.add(item_model(J2, U2, T))
            raise ValueError("rollback probe")
    assert await stand.snapshot(J2) == (None, [])
    assert (await stand.snapshot(J1))[1][0].id == U1


async def test_i03_real_delivery_and_persistence(stand):
    created = await submit(Y, T)
    _, queued = await stand.snapshot(created.id)
    messages = stand.messages()
    assert len(messages) == 2
    assert {args[0] for _, _, args in messages} == {str(item.id) for item in queued}
    assert all(name == "process_job_item" and len(args) == 1 for name, _, args in messages)
    stand.record("broker-before-worker", messages)
    await stand.start("worker")
    check_results(*(await stand.finished(created.id)), "completed", Y, T)
    assert {(e["task_id"], e["item_id"]) for e in stand.calls("task_prerun")} == {
        (task_id, args[0]) for _, task_id, args in messages
    }
    assert {e["url"] for e in stand.calls("extract_info")} == {Y, T}
    assert stand.messages() == []


@pytest.mark.parametrize(("urls", "status"), [((Y, E), "partial"), ((M, E), "failed")])
async def test_i04_parser_failures(stand, urls, status):
    await stand.start("worker")
    created = await submit(*urls)
    check_results(*(await stand.finished(created.id)), status, *urls)


@pytest.mark.parametrize(("failures", "status"), [
    (set(), "completed"), ({Y, T}, "failed"), ({T}, "partial"),
])
async def test_i05_concurrent_finalize(stand, failures, status):
    await seed(stand, J1, (U1, Y), (U2, T))
    barrier = Barrier(3)
    locks = []

    def trace(conn, cursor, statement, parameters, context, executemany):
        if "FOR UPDATE" in statement.upper():
            locks.append(parameters)

    def parse(url, platform):
        barrier.wait(15)
        barrier.wait(15)
        if url in failures:
            raise ParsingError("fixture")
        return ParseResult.model_validate(expected(url, datetime.now(timezone.utc)))

    def run(item_id):
        processor = JobItemProcessor(stand.uow, Mock(parse=parse))
        asyncio.run(processor.process(item_id))

    event.listen(stand.engine.sync_engine, "before_cursor_execute", trace)
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(asyncio.to_thread(run, U1))
            group.create_task(asyncio.to_thread(run, U2))
            await asyncio.to_thread(barrier.wait, 15)
            _, pending = await stand.snapshot(J1)
            assert len(pending) == 2
            assert all(item.status == "running" and item.attempts == 1 for item in pending)
            await asyncio.to_thread(barrier.wait, 15)
    finally:
        event.remove(stand.engine.sync_engine, "before_cursor_execute", trace)

    job, items = await stand.snapshot(J1)
    stand.record("row-lock-parameters", locks)
    assert len(locks) == 4 and all(J1 in params for params in locks)
    assert job.status == status and job.finished_at
    assert len(items) == 2
    for item in items:
        assert item.attempts == 1 and item.finished_at
        if item.url in failures:
            assert (item.status, item.error_type, item.error_message, item.result) == (
                "failed", "ParsingError", "fixture", None,
            )
        else:
            assert item.status == "completed" and item.result.job_item_id == item.id


@pytest.mark.parametrize("fail_at", [1, 2])
async def test_i06_publish_failure_after_commit(stand, fail_at):
    invoked = []
    fault = RuntimeError("publish probe")

    def publish(item_id):
        invoked.append(item_id)
        if len(invoked) == fail_at:
            raise fault
        process_job_item.delay(item_id)

    with pytest.raises(RuntimeError) as caught:
        await submit(Y, T, job_service=JobService(stand.uow, publish))
    assert caught.value is fault
    async with stand.sessions() as session:
        job_id = (await session.scalars(select(Job.id))).one()
    _, items = await stand.snapshot(job_id)
    assert len(items) == 2 and all(i.status == "queued" for i in items)
    item_ids = {item.url: str(item.id) for item in items}
    assert invoked == [item_ids[url] for url in (Y, T)[:fail_at]]
    messages = stand.messages()
    stand.record("broker-after-publish-failure", messages)
    assert [args for _, _, args in messages] == [[i] for i in invoked[:fail_at - 1]]

    await stand.start("worker")
    await asyncio.sleep(float(os.environ.get("PARSER_PLAN_OBSERVE_SECONDS", "60")))
    job, items = await stand.snapshot(job_id)
    by_url = {item.url: item for item in items}
    assert by_url[T].status == "queued" and by_url[T].attempts == 0
    assert by_url[Y].status == ("completed" if fail_at == 2 else "queued")
    assert job.status == ("running" if fail_at == 2 else "queued")
    assert sum(item.result is not None for item in items) == fail_at - 1
    assert len(stand.calls("task_prerun")) == fail_at - 1
    assert stand.messages() == []


async def test_i07_1_early_ack_worker_interruption(stand):
    stand.set_control(hold=True)
    created = await submit(Y)
    [(_, task_id, args)] = stand.messages()
    await stand.start("worker")

    async def barrier_and_ack():
        _, items = await stand.snapshot(created.id)
        [item] = items
        return (stand.calls("extract_info") and item.status == "running"
                and stand.redis.hlen("unacked") == 0
                and not stand.messages() and item)

    item = await until(barrier_and_ack)
    assert item.attempts == 1 and item.result is None and not item.finished_at
    assert str(item.id) == args[0]
    stand.record("early-ack", {"task_id": task_id, "item_id": item.id,
                               "unacked_count": stand.redis.hlen("unacked"),
                               "ready": stand.messages()})
    assert "acks_late=False" in (stand.path / "worker.log").read_text()
    await stand.stop("worker", crash=True)
    stand.set_control()
    await stand.start("worker")
    await asyncio.sleep(float(os.environ.get("PARSER_PLAN_OBSERVE_SECONDS", "60")))
    assert [e["task_id"] for e in stand.calls("task_prerun")] == [task_id]
    _, [item] = await stand.snapshot(created.id)
    assert (item.status, item.attempts, item.result, item.finished_at) == (
        "running", 1, None, None,
    )


async def test_i07_2_duplicate_delivery_keeps_first_result(stand):
    await stand.start("worker")
    created = await submit(Y)
    _, [item] = await stand.finished(created.id)
    original_result = item.result.id
    duplicate = process_job_item.delay(str(item.id))

    async def rejected():
        log = (stand.path / "worker.log").read_text()
        return f"process_job_item[{duplicate.id}] raised unexpected" in log and (
            "UniqueViolationError" in log or "duplicate key value" in log
        )

    await until(rejected)
    assert [e["url"] for e in stand.calls("extract_info")] == [Y, Y]
    job, [replayed] = await stand.snapshot(created.id)
    assert job.status == "completed"
    assert replayed.status == "running" and replayed.attempts == 2
    assert replayed.result.id == original_result
    assert replayed.error_type is replayed.error_message is None


async def test_i08_database_insert_failure_rolls_back_finish(stand, library_doubles):
    await seed(stand, J1, (U1, Y))
    async with stand.engine.begin() as conn:
        await conn.execute(text("""
            CREATE FUNCTION parser_plan_reject_result() RETURNS trigger LANGUAGE plpgsql
            AS $$ BEGIN RAISE EXCEPTION 'parser plan write probe'; END $$;
        """))
        await conn.execute(text("""
            CREATE TRIGGER parser_plan_reject_result BEFORE INSERT ON parse_results
            FOR EACH ROW EXECUTE FUNCTION parser_plan_reject_result()
        """))
    try:
        with pytest.raises(DBAPIError, match="parser plan write probe"):
            await JobItemProcessor(stand.uow).process(U1)
    finally:
        async with stand.engine.begin() as conn:
            await conn.execute(text("DROP TRIGGER parser_plan_reject_result ON parse_results"))
            await conn.execute(text("DROP FUNCTION parser_plan_reject_result()"))
    job, [item] = await stand.snapshot(J1)
    assert [call["url"] for call in stand.calls("extract_info")] == [Y]
    assert job.status == item.status == "running"
    assert item.attempts == 1 and job.started_at and item.started_at
    assert job.finished_at is item.finished_at is item.result is None
    assert item.error_type is item.error_message is None


async def test_i09_b11_job_isolation_and_duplicates(stand):
    await stand.start("worker")
    first = await submit(Y, Y, T)
    check_results(*(await stand.finished(first.id)), "completed", Y, Y, T)
    stand.set_control(title="Второй пакет")
    second = await submit(Y)
    check_results(*(await stand.finished(second.id)), "completed", Y, title="Второй пакет")
    check_results(*(await stand.finished(first.id)), "completed", Y, Y, T)
    read_first = await service().get_job(first.id)
    read_second = await service().get_job(second.id)
    assert len(read_first.items) == 3 and len(read_second.items) == 1
    assert {i.id for i in read_first.items}.isdisjoint(i.id for i in read_second.items)
    assert {i.result.title for i in read_first.items if i.url == Y} == {expected(Y)["title"]}
    assert read_second.items[0].result.title == "Второй пакет"


async def test_i10_direct_parse_bypasses_job_pipeline(stand, library_doubles, monkeypatch):
    parse = Mock(wraps=ParseService.parse)
    monkeypatch.setattr(ParseService, "parse", lambda self, **kwargs: parse(self, **kwargs))
    service_dependency = Mock(side_effect=AssertionError("Job service invoked"))
    publish = Mock(side_effect=AssertionError("Direct parsing published a task"))
    monkeypatch.setitem(app.dependency_overrides, services.get_job_service, service_dependency)
    monkeypatch.setattr(process_job_item, "delay", publish)
    initial = await stand.counts()
    statements = []

    def trace(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(stand.engine.sync_engine, "before_cursor_execute", trace)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            for url in (Y, T, G):
                response = await client.post("/v1/parse", json=request(url))
                actual = ParseResult.model_validate(response.json())
                assert actual.model_dump() == expected(url, actual.observed_at)
    finally:
        event.remove(stand.engine.sync_engine, "before_cursor_execute", trace)
    assert statements == []
    assert {call.kwargs["url"]: call.kwargs["platform"] for call in parse.call_args_list} == {
        url: request(url)["platform"] for url in (Y, T, G)
    }
    assert parse.call_count == 3
    assert await stand.counts() == initial
    service_dependency.assert_not_called()
    publish.assert_not_called()
    assert [e["url"] for e in stand.calls("extract_info")] == [Y, T]
    assert [e["url"] for e in stand.calls("media_info")] == [G]
