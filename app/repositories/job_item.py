from uuid import UUID

from sqlalchemy import select

from app.db.models.job_item import JobItem
from app.repositories.sqlalchemy import SQLAlchemyRepository


class JobItemRepository(SQLAlchemyRepository[JobItem]):
    model = JobItem

    async def get_by_job_id(
        self,
        job_id: UUID,
    ) -> list[JobItem]:
        stmt = (
            select(JobItem)
            .where(JobItem.job_id == job_id)
            .order_by(JobItem.created_at)
        )

        result = await self.session.execute(stmt)

        return list(result.scalars().all())