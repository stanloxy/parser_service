from datetime import datetime, timezone

from instagrapi import Client
from instagrapi.exceptions import ClientError

from app.core.enums import Platform
from app.core.exceptions import MetricUnavailableError, ParsingError
from app.parsers.base import BaseParser
from app.schemas.parser import ParseMetrics, ParseResult


class InstagramParser(BaseParser):
    def __init__(self, session_id: str):
        self.client = Client()
        self.client.login_by_sessionid(session_id)

    def parse(self, url: str) -> ParseResult:
        try:
            media_pk = self.client.media_pk_from_url(url)
            media = self.client.media_info(media_pk)
        except ClientError as exc:
            raise ParsingError(
                f"Failed to parse Instagram post: {url}"
            ) from exc

        views = media.play_count

        if views is None:
            raise MetricUnavailableError(
                "Instagram play count is unavailable"
            )

        return ParseResult(
            platform=Platform.INSTAGRAM,
            input_url=url,
            canonical_url=f"https://www.instagram.com/reel/{media.code}/",
            platform_post_id=str(media.pk),
            title=media.caption_text or None,
            author=media.user.username if media.user else None,
            published_at=media.taken_at,
            observed_at=datetime.now(timezone.utc),
            metrics=ParseMetrics(
                views=views,
                likes=media.like_count,
                comments=media.comment_count,
                reposts=None,
            ),
        )