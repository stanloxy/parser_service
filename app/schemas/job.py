from uuid import UUID

from pydantic import BaseModel, Field

from app.core.enums import JobStatus, Platform, JobItemStatus
from app.schemas.parser import ParseResult



class JobItemCreate(BaseModel):
    url: str
    platform: Platform


class JobCreate(BaseModel):
    items: list[JobItemCreate] = Field(
        min_length=1,
        max_length=500,
    )


class JobCreated(BaseModel):
    id: UUID
    status: JobStatus
    total_items: int


class JobItemRead(BaseModel):
    id: UUID
    url: str
    platform: Platform
    status: JobItemStatus
    attempts: int
    error_type: str | None
    error_message: str | None

    result: ParseResult | None = None


class JobRead(BaseModel):
    id: UUID
    status: JobStatus
    total_items: int
    items: list[JobItemRead]
