from typing import Generic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.base import AbstractRepository, ModelT


class SQLAlchemyRepository(
    AbstractRepository[ModelT],
    Generic[ModelT],
):
    model: type[ModelT]

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, object_id: UUID) -> ModelT | None:
        stmt = select(self.model).where(self.model.id == object_id)

        result = await self.session.execute(stmt)

        return result.scalar_one_or_none()

    async def add(self, model: ModelT) -> ModelT:
        self.session.add(model)
        await self.session.flush()

        return model