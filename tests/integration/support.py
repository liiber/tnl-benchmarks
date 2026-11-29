import asyncio
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.database import DB_URL
from src.ingest.ingest import BenchmarkOutput, ingest_results
from src.types import CommitHash
from src.utils import utcnow

GP7 = {
    "host name": "gp7.fjfi.cvut.cz",
    "CPU model name": "Intel Core i9-9900KF",
    "CPU cores": "8",
    "CPU threads per core": "2",
    "OpenMP enabled": "yes",
    "OpenMP threads": "16",
    "GPU name": "NVIDIA GeForce RTX 5060 Ti",
    "GPU CUDA cores": "4608",
}


async def _execute(statements: Sequence[str]) -> list[list[tuple[Any, ...]]]:
    # A fresh engine per call: these helpers run outside the tests' event loops.
    engine = create_async_engine(DB_URL, poolclass=NullPool)
    results: list[list[tuple[Any, ...]]] = []
    try:
        async with engine.begin() as connection:
            for statement in statements:
                result = await connection.execute(text(statement))
                rows = [tuple(row) for row in result] if result.returns_rows else []
                results.append(rows)
    finally:
        await engine.dispose()
    return results


def run_sql(*statements: str) -> list[list[tuple[Any, ...]]]:
    """Run SQL statements in one transaction; returns the rows of each statement."""
    return asyncio.run(_execute(statements))


async def ingest_log(
    directory: Path,
    lines: Sequence[str | Mapping[str, str]],
    metadata: Mapping[str, str] = GP7,
    benchmark_name: str = "tnl-benchmark-eigen",
    commit: str = "c0ffee00",
    duration: float = 12.5,
) -> None:
    """Store one benchmark run through the real ingest path. Each line is either a
    row (serialized as JSON) or a raw string written to the log as is."""
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / f"{benchmark_name}.log"
    metadata_path = directory / f"{benchmark_name}.metadata.json"
    log_path.write_text(
        "\n".join(line if isinstance(line, str) else json.dumps(line) for line in lines)
        + "\n"
    )
    metadata_path.write_text(json.dumps(metadata))
    now = utcnow()
    output = BenchmarkOutput(
        benchmark_name=benchmark_name,
        metadata_path=str(metadata_path),
        log_path=str(log_path),
        start_time=now,
        end_time=now,
        duration=duration,
    )
    await ingest_results(output, CommitHash(commit))
