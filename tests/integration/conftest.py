import os
from collections.abc import AsyncIterator

import pytest
from alembic.config import Config
from sqlalchemy.exc import DBAPIError

from alembic import command
from src.database import async_engine
from src.environment import ENV
from tests.integration.support import run_sql


@pytest.fixture(scope="session", autouse=True)
def _require_database() -> None:
    try:
        run_sql("SELECT 1")
    except (OSError, DBAPIError) as exc:
        message = (
            f"no test database at {ENV.DB_HOST}:{ENV.DB_PORT} ({exc.__class__.__name__}); "
            "start one with `docker compose -f compose.test.yaml up -d` "
            "and run `DB_PORT=5433 uv run pytest`"
        )
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)


@pytest.fixture
def alembic_config() -> Config:
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture
def empty_database() -> None:
    run_sql("DROP SCHEMA public CASCADE", "CREATE SCHEMA public")


@pytest.fixture
def migrated_database(empty_database: None, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")


@pytest.fixture
async def database(migrated_database: None) -> AsyncIterator[None]:
    """A migrated database for async tests using the application's own engine."""
    yield
    # The engine's pooled connections belong to this test's event loop.
    await async_engine.dispose()
