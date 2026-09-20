from app.api.exception_handlers import (
    job_not_found_handler,
    metric_unavailable_handler,
    parser_not_implemented_handler,
    parsing_error_handler,
    platform_mismatch_handler,
    unsupported_platform_handler,
)
from app.core.exceptions import (
    JobNotFoundError,
    MetricUnavailableError,
    ParserNotImplementedError,
    ParsingError,
    PlatformMismatchError,
    UnsupportedPlatformError,
)


__exception_handlers__ = [
    (UnsupportedPlatformError, unsupported_platform_handler),
    (PlatformMismatchError, platform_mismatch_handler),
    (ParserNotImplementedError, parser_not_implemented_handler),
    (MetricUnavailableError, metric_unavailable_handler),
    (ParsingError, parsing_error_handler),
    (JobNotFoundError, job_not_found_handler),
]
