from abc import ABC, abstractmethod
from typing import Generic, TypeVar
from uuid import UUID

from app.db.mixins import UUIDMixin


ModelT = TypeVar("ModelT", bound=UUIDMixin)


class AbstractRepository(ABC, Generic[ModelT]):

    @abstractmethod
    async def get_by_id(self, object_id: UUID) -> ModelT | None:
        raise NotImplementedError

    @abstractmethod
    async def add(self, model: ModelT) -> ModelT:
        raise NotImplementedError