from collections.abc import AsyncIterator
import os
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("INSTAGRAM_SESSION_ID", "test-session")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://parser@127.0.0.1/parser_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.api.dependencies.services import get_job_service
from app.main import app
from app.services.job import JobService


@pytest.fixture
def mock_job_service() -> AsyncMock:
    return AsyncMock(spec=JobService)


@pytest_asyncio.fixture
async def async_client(mock_job_service: AsyncMock) -> AsyncIterator[AsyncClient]:
    app.dependency_overrides[get_job_service] = lambda: mock_job_service

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
