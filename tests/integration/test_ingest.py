from pathlib import Path

from sqlalchemy import func, select

from src.database import async_session
from src.models.benchmarks import (
    BenchmarkMachine,
    BenchmarkResult,
    BenchmarkResultMetadata,
    BenchmarkRun,
)
from tests.integration.support import GP7, ingest_log

EIGEN_RESULT = {
    "operation": "PI",
    "precision": "double",
    "device": "cuda",
    "performer": "TNL",
    "time": "1.000000e-03",
    "time_stddev": "-nan",
    "loops": "10",
    "iterations": "42",
    "error": "1.0e-12",
}
FAILED_ROW = {"operation": "QR", "device": "cuda", "error": "CUDA out of memory"}
BROKEN_JSON = '{"operation": "GEM", "performer": "a "quoted" name", "time": "2e-3"}'


async def _count(model: type[object]) -> int:
    async with async_session() as session:
        return (
            await session.execute(select(func.count()).select_from(model))
        ).scalar_one()


async def test_a_run_is_stored_without_losing_or_inventing_values(
    database: None, tmp_path: Path
) -> None:
    await ingest_log(tmp_path, [EIGEN_RESULT, FAILED_ROW, BROKEN_JSON], duration=12.5)

    async with async_session() as session:
        run = (await session.execute(select(BenchmarkRun))).scalar_one()
        result = (await session.execute(select(BenchmarkResult))).scalar_one()
        metadata = (
            (await session.execute(select(BenchmarkResultMetadata))).scalars().all()
        )
    assert run.duration == 12.5
    assert result.time == 1.0e-03
    assert result.stddev is None  # "-nan" is not a measurement
    assert result.loops == 10
    assert result.extra_values == {"iterations": "42", "error": "1.0e-12"}
    assert {entry.key: entry.value for entry in metadata} == {
        "precision": "double",
        "device": "cuda",
        "performer": "TNL",
    }


async def test_ingesting_the_same_logs_again_adds_nothing(
    database: None, tmp_path: Path
) -> None:
    await ingest_log(tmp_path, [EIGEN_RESULT])
    await ingest_log(tmp_path, [EIGEN_RESULT])

    assert await _count(BenchmarkRun) == 1
    assert await _count(BenchmarkResult) == 1


async def test_a_new_measurement_of_the_same_commit_is_a_new_run(
    database: None, tmp_path: Path
) -> None:
    await ingest_log(tmp_path / "first", [EIGEN_RESULT])
    await ingest_log(tmp_path / "second", [{**EIGEN_RESULT, "time": "1.1e-03"}])

    assert await _count(BenchmarkRun) == 2


async def test_identical_nodes_are_different_machines(
    database: None, tmp_path: Path
) -> None:
    await ingest_log(tmp_path / "gp7", [EIGEN_RESULT])
    await ingest_log(
        tmp_path / "gp8",
        [{**EIGEN_RESULT, "time": "1.1e-03"}],
        metadata={**GP7, "host name": "gp8.fjfi.cvut.cz"},
    )

    assert await _count(BenchmarkMachine) == 2
