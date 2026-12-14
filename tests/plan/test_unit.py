from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from instagrapi.exceptions import ClientError
from pydantic import ValidationError
from yt_dlp.utils import DownloadError

from app.core.enums import JobItemStatus, JobStatus, Platform
from app.core.exceptions import (
    MetricUnavailableError, ParsingError, PlatformMismatchError, UnsupportedPlatformError,
)
from app.core.platform_detector import detect_platform
from app.db.uow import SQLAlchemyUnitOfWork
from app.parsers import instagram, registry, tiktok, youtube
from app.schemas.job import JobCreate
from app.schemas.parser import ParseResult
from app.services import parse
from app.worker import tasks
from app.worker.processor import JobItemProcessor
from tests.plan.data import (
    E, G, M, OBSERVED, T, T_INFO, U1, X, Y, Y_INFO, batch, expected, invalid_batches,
    media, numbered,
)


@pytest.mark.parametrize(("url", "platform"), [
    (Y, Platform.YOUTUBE),
    ("https://youtu.be/ps000000001", Platform.YOUTUBE),
    ("https://WWW.YouTube.COM/watch?v=ps000000001", Platform.YOUTUBE),
    ("https://m.youtube.com/watch?v=ps000000001", Platform.YOUTUBE),
    (T, Platform.TIKTOK), ("https://vm.tiktok.com/ps/", Platform.TIKTOK),
    (G, Platform.INSTAGRAM), (X, None), ("https://youtube.com.example.org/x", None),
    ("https://youtube.com@example.org/x", None), ("youtube.com/watch?v=1", None),
])
def test_b01_detect_platform(url, platform):
    assert detect_platform(url) is platform


def test_b01_malformed_bracket():
    with pytest.raises(ValueError):
        detect_platform("https://[youtube.com/watch")


PARSERS = [
    (Y, Platform.YOUTUBE, youtube.YouTubeParser),
    (T, Platform.TIKTOK, tiktok.TikTokParser),
    (G, Platform.INSTAGRAM, instagram.InstagramParser),
]


@pytest.mark.parametrize(("url", "platform", "parser_class"), PARSERS)
def test_b02_get_parser(monkeypatch, url, platform, parser_class):
    settings = Mock(return_value=SimpleNamespace(instagram_session_id="test-session"))
    client = Mock()
    monkeypatch.setattr(registry, "get_settings", settings)
    monkeypatch.setattr(instagram, "Client", client)
    assert type(registry.get_parser(platform)) is parser_class
    if url == G:
        settings.assert_called_once_with()
        client.return_value.login_by_sessionid.assert_called_once_with("test-session")
    else:
        settings.assert_not_called()
        client.assert_not_called()


@pytest.mark.parametrize(("url", "platform", "parser_class"), PARSERS)
def test_b03_parse_service_returns_parser_result(monkeypatch, url, platform, parser_class):
    result = ParseResult.model_validate(expected(url))
    parser = Mock(spec=parser_class)
    parser.parse.return_value = result
    factory = Mock(return_value=parser)
    monkeypatch.setattr(parse, "get_parser", factory)

    assert parse.ParseService().parse(url, platform) is result
    factory.assert_called_once_with(platform)
    parser.parse.assert_called_once_with(url)


@pytest.mark.parametrize(("url", "platform", "error"), [
    (X, Platform.YOUTUBE, UnsupportedPlatformError),
    (Y, Platform.TIKTOK, PlatformMismatchError), (Y, None, PlatformMismatchError),
])
def test_b03_invalid_platform_skips_factory(monkeypatch, url, platform, error):
    factory = Mock()
    monkeypatch.setattr(parse, "get_parser", factory)
    with pytest.raises(error):
        parse.ParseService().parse(url, platform)
    factory.assert_not_called()


def test_b03_parser_error_propagates(monkeypatch):
    failure = ParsingError("fixture")
    parser = Mock(spec=tiktok.TikTokParser)
    parser.parse.side_effect = failure
    factory = Mock(return_value=parser)
    monkeypatch.setattr(parse, "get_parser", factory)
    with pytest.raises(ParsingError) as caught:
        parse.ParseService().parse(E, Platform.TIKTOK)
    assert caught.value is failure
    factory.assert_called_once_with(Platform.TIKTOK)
    parser.parse.assert_called_once_with(E)


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        assert tz is not None
        return OBSERVED.astimezone(tz)


@pytest.mark.parametrize(("module", "parser_class", "url", "fixture", "optional", "label"), [
    pytest.param(youtube, youtube.YouTubeParser, Y, Y_INFO, "comment_count", "YouTube", id="B04"),
    pytest.param(tiktok, tiktok.TikTokParser, T, T_INFO, "repost_count", "TikTok", id="B05"),
])
@pytest.mark.parametrize("case", ["success", "zero", "missing-views", "download-error"])
def test_ytdlp_adapter(monkeypatch, module, parser_class, url, fixture, optional, label, case):
    options = MagicMock()
    extract = options.return_value.__enter__.return_value.extract_info
    info = fixture.copy()
    result = expected(url)
    monkeypatch.setattr(module.yt_dlp, "YoutubeDL", options)
    monkeypatch.setattr(module, "datetime", FrozenDatetime)
    parser = parser_class()
    if case == "zero":
        info.pop(optional)
        info["view_count"] = 0
        result["metrics"].update(views=0)
        result["metrics"]["comments" if optional == "comment_count" else "reposts"] = None
    if case == "missing-views":
        info.pop("view_count")
        if module is youtube:
            url = M
    if case == "download-error":
        if module is tiktok:
            url = E
        extract.side_effect = DownloadError("fixture")

    extract.return_value = info
    if case == "missing-views":
        with pytest.raises(MetricUnavailableError) as caught:
            parser.parse(url)
        assert str(caught.value) == f"{label} view count is unavailable"
    elif case == "download-error":
        with pytest.raises(ParsingError) as caught:
            parser.parse(url)
        assert str(caught.value) == f"Failed to parse {label} video: {url}"
        assert caught.value.__cause__ is extract.side_effect
    else:
        assert parser.parse(url).model_dump() == result
    options.assert_called_once_with({"quiet": True, "skip_download": True})
    extract.assert_called_once_with(url, download=False)


@pytest.mark.parametrize("case", ["success", "zero", "missing", "pk", "info", "login"])
def test_b06_instagram_adapter(monkeypatch, case):
    client = Mock()
    client.media_pk_from_url.return_value = 3001
    client.media_info.return_value = media()
    monkeypatch.setattr(instagram, "Client", Mock(return_value=client))
    monkeypatch.setattr(instagram, "datetime", FrozenDatetime)
    failure = ClientError("fixture")
    methods = {"login": client.login_by_sessionid, "pk": client.media_pk_from_url,
               "info": client.media_info}
    if case in methods:
        methods[case].side_effect = failure
    if case == "login":
        with pytest.raises(ClientError) as caught:
            instagram.InstagramParser("test-session")
        assert caught.value is failure
        assert client.mock_calls == [call.login_by_sessionid("test-session")]
        return

    parser = instagram.InstagramParser("test-session")
    if case == "missing":
        client.media_info.return_value = media(play_count=None)
        with pytest.raises(MetricUnavailableError) as caught:
            parser.parse(G)
        assert str(caught.value) == "Instagram play count is unavailable"
    elif case in ("pk", "info"):
        with pytest.raises(ParsingError) as caught:
            parser.parse(G)
        assert str(caught.value) == f"Failed to parse Instagram post: {G}"
        assert caught.value.__cause__ is failure
    else:
        result = expected(G)
        if case == "zero":
            client.media_info.return_value = media(
                play_count=0, caption_text="Описание", user=SimpleNamespace(username="fixture-g"),
            )
            result.update(title="Описание", author="fixture-g")
            result["metrics"]["views"] = 0
        assert parser.parse(G).model_dump() == result

    calls = [call.login_by_sessionid("test-session"), call.media_pk_from_url(G)]
    if case != "pk":
        calls.append(call.media_info(3001))
    assert client.mock_calls == calls


@pytest.mark.parametrize("size", [1, 2, 499, 500])
def test_b07_accepts_valid_sizes(size):
    assert len(JobCreate.model_validate(numbered(size)).items) == size


@pytest.mark.parametrize(("body", "location"), [
    pytest.param(body, location, id=name) for body, location, name in invalid_batches()
])
def test_b07_rejects_invalid_batch(body, location):
    with pytest.raises(ValidationError) as caught:
        JobCreate.model_validate(body)
    assert [error["loc"] for error in caught.value.errors()] == [location]


def test_b07_url_is_string():
    assert JobCreate.model_validate(batch("not-a-url")).items[0].url == "not-a-url"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["success", "body", "commit"])
async def test_b10_transaction_cleanup(case):
    session = AsyncMock()
    uow = SQLAlchemyUnitOfWork(Mock(return_value=session))
    failure = ValueError("body") if case == "body" else RuntimeError("commit")
    if case == "commit":
        session.commit.side_effect = failure

    async def run_transaction():
        async with uow:
            if case == "body":
                raise failure

    if case == "success":
        await run_transaction()
    else:
        with pytest.raises(type(failure)) as caught:
            await run_transaction()
        assert caught.value is failure
    assert session.mock_calls == [
        call.rollback() if case == "body" else call.commit(), call.close(),
    ]
    assert uow.session is None


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["commit", "rollback"])
async def test_b10_inactive_uow(method):
    uow = SQLAlchemyUnitOfWork(Mock())
    with pytest.raises(RuntimeError, match="^Unit of Work is not active$"):
        await getattr(uow, method)()


def test_b12_empty_status_list():
    assert JobItemProcessor()._determine_job_status([]) is JobStatus.COMPLETED


def test_b12_active_statuses_take_precedence():
    processor = JobItemProcessor()
    assert processor._determine_job_status([
        JobItemStatus.FAILED, JobItemStatus.RUNNING,
    ]) is JobStatus.RUNNING


def test_b14_worker_converts_uuid_before_processing(monkeypatch):
    processor = Mock()
    processor.return_value.process = AsyncMock()
    monkeypatch.setattr(tasks, "JobItemProcessor", processor)
    tasks.process_job_item.run(str(U1))
    processor.return_value.process.assert_awaited_once_with(U1)
    processor.reset_mock()
    with pytest.raises(ValidationError) as caught:
        tasks.process_job_item.run("not-a-uuid")
    assert caught.value.errors()[0]["loc"] == ("job_item_id",)
    processor.assert_not_called()
