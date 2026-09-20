from datetime import datetime

from pydantic import BaseModel

from app.core.enums import Platform


class ParseRequest(BaseModel):
    url: str
    platform: Platform | None


class ParseMetrics(BaseModel):
    views: int
    likes: int | None = None
    comments: int | None = None
    reposts: int | None = None


class ParseResult(BaseModel):
    platform: Platform | None

    input_url: str
    canonical_url: str | None = None
    platform_post_id: str | None = None

    title: str | None = None
    author: str | None = None
    published_at: datetime | None = None

    observed_at: datetime

    metrics: ParseMetrics