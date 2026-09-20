from app.core.enums import Platform
from app.core.platform_detector import detect_platform
from app.parsers.registry import get_parser
from app.schemas.parser import ParseResult
from app.core.exceptions import UnsupportedPlatformError, PlatformMismatchError


class ParseService:
    def parse(
        self,
        url: str,
        platform: Platform,
    ) -> ParseResult:

        detected_platform = detect_platform(url)

        if detected_platform is None:
            raise UnsupportedPlatformError("Unsupported platform")

        if detected_platform != platform:
            raise PlatformMismatchError(
                f"Platform mismatch: expected '{platform}', "
                f"detected '{detected_platform}'"
            )

        parser = get_parser(platform)

        return parser.parse(url)