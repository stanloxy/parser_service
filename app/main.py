from fastapi import FastAPI

from app.api.exception_handlers import (
    metric_unavailable_handler,
    parser_not_implemented_handler,
    platform_mismatch_handler,
    unsupported_platform_handler,
    parsing_error_handler
)
from app.core.exceptions import (
    MetricUnavailableError,
    ParserNotImplementedError,
    PlatformMismatchError,
    UnsupportedPlatformError,
    ParsingError
)

from app.api.routers import __routers__


app = FastAPI(
    title="Parser Service",
    version="0.1.0",
)

app.add_exception_handler(
    UnsupportedPlatformError,
    unsupported_platform_handler,
)

app.add_exception_handler(
    PlatformMismatchError,
    platform_mismatch_handler,
)

app.add_exception_handler(
    ParserNotImplementedError,
    parser_not_implemented_handler,
)

app.add_exception_handler(
    MetricUnavailableError,
    metric_unavailable_handler,
)

app.add_exception_handler(
    ParsingError,
    parsing_error_handler,
)

for router in __routers__:
    app.include_router(router, prefix="/v1")


@app.get("/health")
async def health():
    return {"status": "ok"}