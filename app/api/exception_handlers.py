from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.exceptions import (
    JobNotFoundError,
    MetricUnavailableError,
    ParserNotImplementedError,
    ParsingError,
    PlatformMismatchError,
    UnsupportedPlatformError,
)


async def unsupported_platform_handler(
    request: Request,
    exc: UnsupportedPlatformError,
) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "error": "unsupported_platform",
            "message": str(exc),
        },
    )


async def platform_mismatch_handler(
    request: Request,
    exc: PlatformMismatchError,
) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "error": "platform_mismatch",
            "message": str(exc),
        },
    )


async def parser_not_implemented_handler(
    request: Request,
    exc: ParserNotImplementedError,
) -> JSONResponse:
    return JSONResponse(
        status_code=501,
        content={
            "error": "parser_not_implemented",
            "message": str(exc),
        },
    )


async def metric_unavailable_handler(
    request: Request,
    exc: MetricUnavailableError,
) -> JSONResponse:
    return JSONResponse(
        status_code=502,
        content={
            "error": "metric_unavailable",
            "message": str(exc),
        },
    )


async def parsing_error_handler(
    request: Request,
    exc: ParsingError,
) -> JSONResponse:
    return JSONResponse(
        status_code=502,
        content={
            "error": "parsing_error",
            "message": str(exc),
        },
    )


async def job_not_found_handler(
    request: Request,
    exc: JobNotFoundError,
) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "error": "job_not_found",
            "message": str(exc),
        },
    )
