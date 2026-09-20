from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.dependencies.services import get_job_service
from app.schemas.job import JobCreate, JobCreated, JobRead
from app.services.job import JobService


router = APIRouter(
    prefix="/jobs",
    tags=["jobs"],
)


@router.post(
    "",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_job(
    data: JobCreate,
    service: Annotated[JobService, Depends(get_job_service)],
) -> JobCreated:
    return await service.create_job(data)


@router.get(
    "/{job_id}",
    response_model=JobRead,
)
async def get_job(
    job_id: UUID,
    service: Annotated[JobService, Depends(get_job_service)],
) -> JobRead:
    return await service.get_job(job_id)