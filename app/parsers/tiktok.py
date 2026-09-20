from datetime import datetime, timezone

import yt_dlp
from yt_dlp.utils import DownloadError

from app.core.enums import Platform
from app.core.exceptions import MetricUnavailableError, ParsingError
from app.parsers.base import BaseParser
from app.schemas.parser import ParseMetrics, ParseResult


class TikTokParser(BaseParser):
    def parse(self, url: str) -> ParseResult:
        options = {
            "quiet": True,
            "skip_download": True,
        }

        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False)

        except DownloadError as exc:
            raise ParsingError(
                f"Failed to parse TikTok video: {url}"
            ) from exc

        post_views = info.get("view_count")

        if post_views is None:
            raise MetricUnavailableError(
                "TikTok view count is unavailable"
            )

        return ParseResult(
            platform=Platform.TIKTOK,
            input_url=url,
            canonical_url=info.get("webpage_url"),
            platform_post_id=info.get("id"),
            title=info.get("title"),
            author=info.get("uploader"),
            published_at=info.get("timestamp"),
            observed_at=datetime.now(timezone.utc),
            metrics=ParseMetrics(
                views=post_views,
                likes=info.get("like_count"),
                comments=info.get("comment_count"),
                reposts=info.get("repost_count"),
            ),
        )