from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from app.core.enums import JobItemStatus, JobStatus, Platform
from app.core.exceptions import JobNotFoundError
from app.schemas.job import JobCreated, JobItemRead, JobRead
from app.schemas.parser import ParseMetrics, ParseResult


@pytest.mark.asyncio
async def test_create_job_success(
    async_client: AsyncClient,
    mock_job_service: AsyncMock,
) -> None:
    job_id = uuid4()
    mock_job_service.create_job.return_value = JobCreated(
        id=job_id,
        status=JobStatus.QUEUED,
        total_items=1,
    )

    response = await async_client.post(
        "/v1/jobs",
        json={"items": [{"url": "https://youtu.be/example", "platform": "youtube"}]},
    )

    assert response.status_code == 202
    assert response.json() == {
        "id": str(job_id),
        "status": "queued",
        "total_items": 1,
    }
    mock_job_service.create_job.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_job_validation_error(async_client: AsyncClient) -> None:
    response = await async_client.post("/v1/jobs", json={"items": []})

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_get_job_success(
    async_client: AsyncClient,
    mock_job_service: AsyncMock,
) -> None:
    job_id = uuid4()
    item_id = uuid4()
    mock_job_service.get_job.return_value = JobRead(
        id=job_id,
        status=JobStatus.QUEUED,
        total_items=1,
        items=[
            JobItemRead(
                id=item_id,
                url="https://youtu.be/example",
                platform=Platform.YOUTUBE,
                status=JobItemStatus.QUEUED,
                attempts=0,
                error_type=None,
                error_message=None,
            )
        ],
    )

    response = await async_client.get(f"/v1/jobs/{job_id}")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(job_id),
        "status": "queued",
        "total_items": 1,
        "items": [
            {
                "id": str(item_id),
                "url": "https://youtu.be/example",
                "platform": "youtube",
                "status": "queued",
                "attempts": 0,
                "error_type": None,
                "error_message": None,
                "result": None,
            }
        ],
    }
    mock_job_service.get_job.assert_awaited_once_with(job_id)


@pytest.mark.asyncio
async def test_get_job_with_result_success(
    async_client: AsyncClient,
    mock_job_service: AsyncMock,
) -> None:
    job_id = uuid4()
    item_id = uuid4()
    mock_job_service.get_job.return_value = JobRead(
        id=job_id,
        status=JobStatus.COMPLETED,
        total_items=1,
        items=[
            JobItemRead(
                id=item_id,
                url="https://youtu.be/example",
                platform=Platform.YOUTUBE,
                status=JobItemStatus.COMPLETED,
                attempts=1,
                error_type=None,
                error_message=None,
                result=ParseResult(
                    platform=Platform.YOUTUBE,
                    input_url="https://youtu.be/example",
                    canonical_url="https://www.youtube.com/watch?v=example",
                    platform_post_id="example",
                    title="Example video",
                    author="Example author",
                    published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    observed_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                    metrics=ParseMetrics(
                        views=1500,
                        likes=100,
                        comments=10,
                        reposts=5,
                    ),
                ),
            )
        ],
    )

    response = await async_client.get(f"/v1/jobs/{job_id}")

    assert response.status_code == 200
    assert response.json()["items"][0]["result"] == {
        "platform": "youtube",
        "input_url": "https://youtu.be/example",
        "canonical_url": "https://www.youtube.com/watch?v=example",
        "platform_post_id": "example",
        "title": "Example video",
        "author": "Example author",
        "published_at": "2026-01-01T00:00:00Z",
        "observed_at": "2026-01-02T00:00:00Z",
        "metrics": {
            "views": 1500,
            "likes": 100,
            "comments": 10,
            "reposts": 5,
        },
    }


@pytest.mark.asyncio
async def test_get_job_not_found(
    async_client: AsyncClient,
    mock_job_service: AsyncMock,
) -> None:
    job_id = uuid4()
    mock_job_service.get_job.side_effect = JobNotFoundError(job_id)

    response = await async_client.get(f"/v1/jobs/{job_id}")

    assert response.status_code == 404
    assert response.json() == {
        "error": "job_not_found",
        "message": f"Job {job_id} not found",
    }


@pytest.mark.asyncio
async def test_get_job_invalid_uuid(
    async_client: AsyncClient,
    mock_job_service: AsyncMock,
) -> None:
    response = await async_client.get("/v1/jobs/not-a-uuid")

    assert response.status_code == 422
    mock_job_service.get_job.assert_not_awaited()
