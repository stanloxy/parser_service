import os
from pathlib import Path
from unittest.mock import patch

import pytest
import pytest_asyncio

from app.api.dependencies import services
from tests.plan.runtime import configure_celery
from tests.plan.stand import Stand


@pytest_asyncio.fixture
async def stand(tmp_path, request):
    db_url = os.environ.get("PARSER_PLAN_DATABASE_URL")
    redis_url = os.environ.get("PARSER_PLAN_REDIS_URL")
    if not db_url or not redis_url:
        pytest.skip("Set PARSER_PLAN_DATABASE_URL and PARSER_PLAN_REDIS_URL for the isolated stand")

    artifacts = os.environ.get("PARSER_PLAN_ARTIFACTS")
    path = Path(artifacts).resolve() / tmp_path.name if artifacts else tmp_path
    if artifacts:
        path.mkdir(parents=True, exist_ok=False)
    stand = Stand(path, db_url, redis_url)
    app = configure_celery()
    original = app.conf.broker_url
    app.conf.broker_url = redis_url
    try:
        with patch.object(services, "SessionFactory", stand.sessions):
            await stand.reset()
            yield stand
    finally:
        try:
            await stand.close()
        finally:
            app.conf.broker_url = original
