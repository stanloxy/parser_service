from datetime import datetime, timezone

import yt_dlp
from yt_dlp.utils import DownloadError

from app.parsers.base import BaseParser
from app.schemas.parser import ParseMetrics, ParseResult
from app.core.enums import Platform
from app.core.exceptions import MetricUnavailableError, ParsingError


class YouTubeParser(BaseParser):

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
                f"Failed to parse YouTube video: {url}"
            ) from exc

        post_id = info.get("id")
        post_title = info.get("title")
        post_author = info.get("uploader")
        published_at = info.get("timestamp")
        post_views = info.get("view_count")
        post_likes = info.get("like_count")
        post_comments = info.get("comment_count")
        canonical_url=info.get("webpage_url")

        if post_views is None:
            raise MetricUnavailableError(
                "YouTube view count is unavailable"
            )

        

        return ParseResult(
            platform=Platform.YOUTUBE,
            input_url=url,
            canonical_url=canonical_url,
            platform_post_id=post_id,
            title=post_title,
            author=post_author,
            published_at=published_at,
            observed_at=datetime.now(timezone.utc),
            metrics=ParseMetrics(
                views=post_views,
                likes=post_likes,
                comments=post_comments,
            ),
        )
