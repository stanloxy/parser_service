import asyncio
import os
import time
from collections import Counter
from datetime import datetime, timezone
from uuid import UUID

import httpx
import pytest
import pytest_asyncio

from app.schemas.parser import ParseResult
from tests.plan.data import E, ERRORS, G, J2, M, T, X, Y, expected, invalid_batches, numbered
from tests.plan.data import batch, request
from tests.plan.stand import TERMINAL

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client(stand):
    await stand.start("api")
    async with httpx.AsyncClient(base_url=stand.base_url, trust_env=False) as client:
        client.event_hooks["response"].append(log_http(stand))
        yield client


def log_http(stand):
    async def log(response):
        import json

        body = (await response.aread()).decode()
        with (stand.path / "http.jsonl").open("a") as stream:
            stream.write(json.dumps({
                "time": datetime.now(timezone.utc).isoformat(),
                "method": response.request.method, "path": response.request.url.path,
                "request": response.request.content.decode(),
                "status": response.status_code, "response": body,
            }, ensure_ascii=False) + "\n")
    return log


def assert_result(data, url, lower, upper):
    actual = ParseResult.model_validate(data)
    assert set(data) == set(ParseResult.model_fields)
    assert set(data["metrics"]) == {"views", "likes", "comments", "reposts"}
    assert actual.observed_at.utcoffset().total_seconds() == 0
    assert lower <= actual.observed_at <= upper
    assert actual.model_dump() == expected(url, actual.observed_at)


async def check_batch(stand, client, body, status, timeout=60):
    await stand.start("worker")
    lower = datetime.now(timezone.utc)
    created = await client.post("/v1/jobs", json=body)
    assert created.status_code == 202, created.text
    job = created.json()
    job_id = UUID(job["id"])
    size = len(body["items"])
    assert job == {"id": str(job_id), "status": "queued", "total_items": size}
    deadline = time.monotonic() + timeout
    inputs = Counter((row["url"], row["platform"]) for row in body["items"])
    while True:
        response = await client.get(f"/v1/jobs/{job_id}")
        upper = datetime.now(timezone.utc)
        assert response.status_code == 200, response.text
        read = response.json()
        assert set(read) == {"id", "status", "total_items", "items"}
        assert (read["id"], read["total_items"]) == (str(job_id), size)
        assert Counter((i["url"], i["platform"]) for i in read["items"]) == inputs
        assert len({UUID(i["id"]) for i in read["items"]}) == size
        if read["status"] in TERMINAL:
            assert read["status"] == status
            break
        assert read["status"] in ("queued", "running")
        assert time.monotonic() < deadline, f"{job_id} last status: {read['status']}"
        await asyncio.sleep(1)
    for item in read["items"]:
        assert set(item) == {
            "id", "url", "platform", "status", "attempts", "error_type", "error_message", "result",
        }
        assert item["attempts"] == 1
        if item["url"] in ERRORS:
            assert item["status"] == "failed"
            assert (item["error_type"], item["error_message"]) == ERRORS[item["url"]]
            assert item["result"] is None
        else:
            assert item["status"] == "completed"
            assert item["error_type"] is item["error_message"] is None
            assert_result(item["result"], item["url"], lower, upper)


async def test_a01_full_success(stand, client):
    await check_batch(stand, client, batch(Y, T, G), "completed")


@pytest.mark.parametrize("size", [1, 500])
async def test_a02_1_batch_boundaries(stand, client, size):
    await check_batch(stand, client, numbered(size), "completed", 180 if size == 500 else 60)


def assert_validation(response, location):
    assert response.status_code == 422, response.text
    assert location in [e["loc"] for e in response.json()["detail"]]


@pytest.mark.parametrize(("body", "location"), [
    pytest.param(body, location, id=name) for body, location, name in invalid_batches()
])
async def test_a02_invalid_job_has_no_side_effects(stand, client, body, location):
    before = await stand.counts()
    response = await client.post("/v1/jobs", json=body)
    assert_validation(response, ["body", *location])
    assert await stand.counts() == before


async def test_a03_unknown_and_malformed_uuid(client):
    response = await client.get(f"/v1/jobs/{J2}")
    assert response.status_code == 404
    assert response.json() == {"error": "job_not_found", "message": f"Job {J2} not found"}
    assert_validation(await client.get("/v1/jobs/not-a-uuid"), ["path", "job_id"])


@pytest.mark.parametrize("url", [Y, T, G])
async def test_a04_direct_parse_success(client, url):
    lower = datetime.now(timezone.utc)
    response = await client.post("/v1/parse", json=request(url))
    assert response.status_code == 200, response.text
    assert_result(response.json(), url, lower, datetime.now(timezone.utc))


@pytest.mark.parametrize(("body", "status", "error", "message"), [
    (request(X), 400, "unsupported_platform", "Unsupported platform"),
    (request(Y) | {"platform": "tiktok"}, 400, "platform_mismatch",
     "Platform mismatch: expected 'tiktok', detected 'youtube'"),
    (request(M), 502, "metric_unavailable", ERRORS[M][1]),
    (request(E), 502, "parsing_error", ERRORS[E][1]),
    (request(Y) | {"platform": None}, 400, "platform_mismatch",
     "Platform mismatch: expected 'None', detected 'youtube'"),
])
async def test_a04_direct_parse_domain_errors(client, body, status, error, message):
    response = await client.post("/v1/parse", json=body)
    assert response.status_code == status
    assert response.json() == {"error": error, "message": message}


async def test_a04_direct_parse_requires_platform(client):
    assert_validation(await client.post("/v1/parse", json={"url": Y}), ["body", "platform"])


@pytest.mark.parametrize("failure", ["malformed", "login"])
async def test_a04_unhandled_error_is_plain_text(stand, client, failure):
    if failure == "login":
        stand.set_control(login_error=True)
    body = request(G) if failure == "login" else request("https://[youtube.com/watch")
    response = await client.post("/v1/parse", json=body)
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert response.headers["content-type"].startswith("text/plain")


async def test_a05_partial_success(stand, client):
    await check_batch(stand, client, batch(Y, E), "partial")


async def test_a06_all_failed(stand, client):
    await check_batch(stand, client, batch(M, E), "failed")


async def test_a07_liveness_with_and_without_dependencies(stand, client):
    initial = await client.get("/health")
    assert initial.status_code == 200 and initial.json() == {"status": "ok"}
    if not all(os.environ.get(f"PARSER_PLAN_{action}_DEPS") for action in ("STOP", "START")):
        pytest.skip("Configure commands to stop and restart the isolated PostgreSQL and Redis")
    try:
        await asyncio.to_thread(stand.dependency_action, "stop")
        result = await client.get("/health")
        assert result.status_code == 200 and result.json() == {"status": "ok"}
    finally:
        await asyncio.to_thread(stand.dependency_action, "start")
