from app.db.models.job import Job
from app.repositories.sqlalchemy import SQLAlchemyRepository


class JobRepository(SQLAlchemyRepository[Job]):
    model = Job