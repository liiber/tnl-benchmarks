import asyncio
import json
from typing import Any

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import src.models  # noqa: F401 — registers every table on Base.metadata
from alembic import command
from src.database import DB_URL, Base
from src.ingest.mappers import parse_machine_info
from tests.integration.support import GP7, run_sql


def _schema_diff(connection: Connection) -> list[Any]:
    diff: list[Any] = compare_metadata(
        MigrationContext.configure(connection), Base.metadata
    )
    return diff


async def _diff_against_models() -> list[Any]:
    engine = create_async_engine(DB_URL, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(_schema_diff)
    finally:
        await engine.dispose()


def test_migrations_build_exactly_the_schema_of_the_models(
    migrated_database: None,
) -> None:
    assert asyncio.run(_diff_against_models()) == []


def test_upgrading_existing_data_keeps_and_cleans_it(
    empty_database: None, alembic_config: Config
) -> None:
    # The schema and the kind of data deployed on GPX before 0002.
    command.upgrade(alembic_config, "0001")
    run_sql(
        "INSERT INTO benchmark (benchmark_name) VALUES ('tnl-benchmark-linear-solvers')",
        "INSERT INTO benchmark_machine (machine_hash, cpu_cores, cpu_max_frequency,"
        " cpu_threads_per_core, openmp_enabled, openmp_threads, cpu_model_name, gpu_name,"
        " gpu_cuda_cores, host_name) VALUES ('old-hash', 8, 0, 2, true, 16,"
        " 'Intel Core i9-9900KF', 'NVIDIA GeForce RTX 5060 Ti', 4608, 'gp7.fjfi.cvut.cz')",
        "INSERT INTO benchmark_operation (benchmark_id, operation_name) VALUES (1, 'CG')",
        "INSERT INTO benchmark_run (run_hash, benchmark_id, machine_id, start_time,"
        " end_time, duration, source_url, source_version)"
        " VALUES ('r1', 1, 1, now(), now(), 0, 'x', 'abc')",
        "INSERT INTO benchmark_result (operation_id, run_id, time, stddev, stddev_time,"
        " loops) VALUES (1, 1, 0.5, 0, 0, 0), (1, 1, 0.7, 0.01, 0.02, 10)",
        "INSERT INTO benchmark_result_metadata (result_id, key, value) VALUES"
        " (1, 'performer', 'TNL'), (1, 'iterations', '42'),"
        " (1, 'Diff.Max vs cuBLAS', '0.0'), (2, 'performer', 'TNL')",
    )

    command.upgrade(alembic_config, "head")

    results, metadata, machines = run_sql(
        "SELECT loops, extra_values::text FROM benchmark_result ORDER BY id",
        "SELECT result_id, key FROM benchmark_result_metadata ORDER BY result_id, key",
        "SELECT machine_hash, cpu_max_frequency FROM benchmark_machine",
    )
    assert [(loops, json.loads(extra)) for loops, extra in results] == [
        (None, {"iterations": "42", "Diff.Max vs cuBLAS": "0.0"}),
        (10, {}),
    ]
    assert metadata == [(1, "performer"), (2, "performer")]
    ((machine_hash, cpu_max_frequency),) = machines
    assert cpu_max_frequency is None
    # The application must find this machine again instead of creating a second one.
    assert machine_hash == parse_machine_info(GP7).machine_hash
