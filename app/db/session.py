from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import get_settings


settings = get_settings()

engine = create_async_engine(
    settings.database_url,
)

SessionFactory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

worker_engine = create_async_engine(
    settings.database_url,
    poolclass=NullPool,
)

WorkerSessionFactory = async_sessionmaker(
    bind=worker_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db():
    async with SessionFactory() as session:
        yield session
