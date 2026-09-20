from app.core.config import get_settings
from app.core.enums import Platform
from app.core.exceptions import ParserNotImplementedError
from app.parsers.base import BaseParser
from app.parsers.instagram import InstagramParser
from app.parsers.tiktok import TikTokParser
from app.parsers.youtube import YouTubeParser


def get_parser(platform: Platform) -> BaseParser:
    match platform:
        case Platform.YOUTUBE:
            return YouTubeParser()

        case Platform.TIKTOK:
            return TikTokParser()

        case Platform.INSTAGRAM:
            settings = get_settings()

            return InstagramParser(
                session_id=settings.instagram_session_id,
            )

        case _:
            raise ParserNotImplementedError(
                f"Parser for platform '{platform}' is not implemented"
            )