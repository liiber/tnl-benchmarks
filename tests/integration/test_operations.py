import asyncio
import logging
from pathlib import Path

import pytest

from src.database import _run_migrations_sync, async_engine
from src.scripts import diagnose
from tests.integration.support import ingest_log


def test_running_migrations_keeps_the_application_logging(
    empty_database: None,
) -> None:
    root = logging.getLogger()
    handlers_before = list(root.handlers)
    application_logger = logging.getLogger("src.ingest.ingest")
    application_logger.disabled = False

    _run_migrations_sync()

    assert root.handlers == handlers_before
    assert not application_logger.disabled


async def _ingest_one_run(directory: Path) -> None:
    try:
        await ingest_log(directory, [{"operation": "copy", "time": "1e-3"}])
    finally:
        await async_engine.dispose()


def test_diagnose_reports_the_database(
    migrated_database: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asyncio.run(_ingest_one_run(tmp_path))

    diagnose.main()

    output = capsys.readouterr().out
    database_section = output.split("== database ==")[1].split("==")[0]
    assert "migration: 0002 (head: 0002)" in database_section
    assert "rows in benchmark_run: 1" in database_section
    assert "tnl-benchmark-eigen on gp7.fjfi.cvut.cz" in database_section
    assert "ERROR" not in database_section
