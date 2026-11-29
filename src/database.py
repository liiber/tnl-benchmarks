import asyncio
import logging
from collections.abc import AsyncIterator

from alembic.config import Config
from sqlalchemy import Integer, String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from alembic import command
from src.environment import ENV
from src.types import (
    BenchmarkId,
    CommitHash,
    MachineHash,
    MachineId,
    OperationId,
    ResultId,
    RunHash,
    RunId,
)

DB_URL = f"postgresql+asyncpg://{ENV.DB_USER}:{ENV.DB_PASSWORD}@{ENV.DB_HOST}:{ENV.DB_PORT}/{ENV.DB_NAME}"

logger = logging.getLogger(__name__)

DB_CONNECT_RETRIES = 10
DB_CONNECT_RETRY_DELAY_SECONDS = 2


async_engine = create_async_engine(DB_URL, echo=False, future=True)

async_session = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    type_annotation_map = {
        BenchmarkId: Integer(),
        MachineId: Integer(),
        OperationId: Integer(),
        RunId: Integer(),
        ResultId: Integer(),
        CommitHash: String(),
        MachineHash: String(),
        RunHash: String(),
    }


def _run_migrations_sync() -> None:
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")


async def _check_db_connection() -> None:
    async with async_engine.connect():
        pass


async def wait_for_db() -> None:
    for attempt in range(DB_CONNECT_RETRIES):
        try:
            await _check_db_connection()
        except Exception as exc:
            logger.warning(
                "Database not ready (%d/%d): %s", attempt + 1, DB_CONNECT_RETRIES, exc
            )
            await asyncio.sleep(DB_CONNECT_RETRY_DELAY_SECONDS)
            continue
        await asyncio.to_thread(_run_migrations_sync)
        return
    raise RuntimeError("Database failed to start")


async def get_async_db() -> AsyncIterator[AsyncSession]:
    async with async_session() as session:
        yield session
