from app.db.models.job import Job
from app.repositories.sqlalchemy import SQLAlchemyRepository

from sqlalchemy import select
from uuid import UUID

class JobRepository(SQLAlchemyRepository[Job]):
    model = Job

    async def get_by_id_for_update(
            self,
            job_id: UUID,
            ) -> Job | None:
        stmt = (
            select(Job)
            .where(Job.id == job_id)
            .with_for_update()
        )

        result = await self.session.execute(stmt)

        return result.scalar_one_or_none()
