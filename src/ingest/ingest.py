import contextlib
import fnmatch
import json
import logging
import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import async_session
from src.environment import ENV
from src.ingest.mappers import MachineInfo, parse_machine_info
from src.ingest.parsers import ParsedRow, parse_log, parse_metadata
from src.ingest.runner_config import RunnerConfig, load_runner_config
from src.ingest.utils import (
    TNL_REPO_PATH,
    TNL_REPO_URL,
    WORKSPACE_PATH,
    build_tnl,
    compute_run_hash,
    get_git_commit_hash,
    get_or_create,
    git_clone_or_pull,
    run_command,
)
from src.models.benchmarks import (
    Benchmark,
    BenchmarkMachine,
    BenchmarkOperation,
    BenchmarkResult,
    BenchmarkResultMetadata,
    BenchmarkRun,
)
from src.types import CommitHash, RunHash
from src.utils import utcnow

TNL_BENCHMARKS_BUILD_OUTPUT_DIR = f"{TNL_REPO_PATH}/build/bin"
BENCHMARK_METADATA_FILE_SUFFIX = ".metadata.json"
BENCHMARK_LOG_FILE_SUFFIX = ".log"
BENCHMARK_CONFIG_FILE = "benchmarks.toml"
TNL_BENCHMARK_PREFIX = "tnl-benchmark-"
TNL_RUNNER_SCRIPT = f"{TNL_REPO_PATH}/src/Tools/tnl-run-benchmarks.py"

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BenchmarkOutput:
    benchmark_name: str
    metadata_path: str
    log_path: str
    start_time: datetime
    end_time: datetime
    duration: float | None


def _load_benchmark_config() -> RunnerConfig:
    if not os.path.exists(BENCHMARK_CONFIG_FILE):
        raise FileNotFoundError(
            f"{BENCHMARK_CONFIG_FILE} not found in {os.getcwd()}; "
            "without it every benchmark would silently run with TNL defaults."
        )
    return load_runner_config(BENCHMARK_CONFIG_FILE)


def _is_selected(runner_name: str) -> bool:
    included = any(
        fnmatch.fnmatch(runner_name, pattern) for pattern in ENV.TNL_BENCHMARK_INCLUDE
    )
    excluded = any(
        fnmatch.fnmatch(runner_name, pattern) for pattern in ENV.TNL_BENCHMARK_EXCLUDE
    )
    return included and not excluded


def _discover_benchmark_binaries() -> list[str]:
    # The same rule as discover_benchmarks in TNL's runner: executable files whose
    # name starts with the prefix.
    bin_dir = Path(TNL_BENCHMARKS_BUILD_OUTPUT_DIR)
    if not bin_dir.is_dir():
        logger.warning("Benchmark directory %s does not exist", bin_dir)
        return []
    found = sorted(
        path.name
        for path in bin_dir.iterdir()
        if path.name.startswith(TNL_BENCHMARK_PREFIX)
        and path.is_file()
        and os.access(path, os.X_OK)
    )
    selected = [
        name for name in found if _is_selected(name.removeprefix(TNL_BENCHMARK_PREFIX))
    ]
    logger.info(
        "Found %d benchmarks in %s, %d selected", len(found), bin_dir, len(selected)
    )
    logger.debug("Selected benchmarks: %s", selected)
    logger.debug("Not selected: %s", sorted(set(found) - set(selected)))
    return selected


def _output_file_paths(benchmark_name: str) -> tuple[str, str]:
    directory = TNL_BENCHMARKS_BUILD_OUTPUT_DIR
    return (
        os.path.join(directory, f"{benchmark_name}{BENCHMARK_METADATA_FILE_SUFFIX}"),
        os.path.join(directory, f"{benchmark_name}{BENCHMARK_LOG_FILE_SUFFIX}"),
    )


def _existing_output_paths(benchmark_name: str) -> tuple[str, str] | None:
    metadata_path, log_path = _output_file_paths(benchmark_name)
    if not os.path.exists(metadata_path) or not os.path.exists(log_path):
        logger.warning("Missing output files for %s, skipping", benchmark_name)
        return None
    return metadata_path, log_path


def _run_with_tnl_runner(runner_name: str, config: RunnerConfig) -> None:
    with tempfile.TemporaryDirectory() as config_dir:
        # JSON is valid YAML, which the runner reads without us depending on PyYAML.
        config_path = os.path.join(config_dir, "benchmarks.yaml")
        with open(config_path, "w") as config_file:
            json.dump(config.to_runner_json(), config_file)
        command = [
            "uv",
            "run",
            "--script",
            TNL_RUNNER_SCRIPT,
            "--config",
            config_path,
            "--benchmark",
            runner_name,
            "--continue-on-error",
        ]
        logger.debug("Runner config: %s", json.dumps(config.to_runner_json()))
        run_command(command, timeout=ENV.TNL_BENCHMARK_TIMEOUT_SECONDS)


def _archive(output: BenchmarkOutput, config: RunnerConfig, archive_dir: Path) -> None:
    """Keep the raw output of every run, so that it can be parsed again later."""
    archive_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(output.log_path, archive_dir)
    shutil.copy2(output.metadata_path, archive_dir)
    runner_config_path = archive_dir / f"{output.benchmark_name}.runner-config.json"
    runner_config_path.write_text(json.dumps(config.to_runner_json(), indent=2))
    logger.debug("Archived the output of %s in %s", output.benchmark_name, archive_dir)


def _execute_benchmark(
    benchmark_name: str, base_config: RunnerConfig, archive_dir: Path | None
) -> BenchmarkOutput | None:
    timeout = ENV.TNL_BENCHMARK_TIMEOUT_SECONDS
    logger.info(
        "Running %s (timeout: %s)",
        benchmark_name,
        f"{timeout} s" if timeout else "none",
    )

    # A benchmark that is skipped or crashes before writing would otherwise leave the
    # output of an earlier run behind, which would then be stored as a new run.
    for stale_path in _output_file_paths(benchmark_name):
        with contextlib.suppress(FileNotFoundError):
            os.remove(stale_path)

    _, log_path = _output_file_paths(benchmark_name)
    runner_name = benchmark_name.removeprefix(TNL_BENCHMARK_PREFIX)
    config = base_config.for_single_benchmark(
        runner_name, TNL_BENCHMARKS_BUILD_OUTPUT_DIR, log_path
    )
    start_time = utcnow()
    try:
        _run_with_tnl_runner(runner_name, config)
    except subprocess.TimeoutExpired:
        logger.warning("%s timed out after %s s, skipping", benchmark_name, timeout)
        return None
    except Exception as exc:
        logger.error(
            "%s failed: %s",
            benchmark_name,
            exc,
            exc_info=logger.isEnabledFor(logging.DEBUG),
        )
        return None
    end_time = utcnow()

    paths = _existing_output_paths(benchmark_name)
    if paths is None:
        return None
    metadata_path, log_path = paths
    output = BenchmarkOutput(
        benchmark_name=benchmark_name,
        metadata_path=metadata_path,
        log_path=log_path,
        start_time=start_time,
        end_time=end_time,
        duration=(end_time - start_time).total_seconds(),
    )
    logger.info("%s finished in %.1f s", benchmark_name, output.duration)
    if archive_dir is not None:
        _archive(output, config, archive_dir)
    return output


def _collect_existing_output(benchmark_name: str) -> BenchmarkOutput | None:
    logger.info("Collecting existing results of %s", benchmark_name)
    paths = _existing_output_paths(benchmark_name)
    if paths is None:
        return None
    metadata_path, log_path = paths
    # The real start and end of a run that happened earlier are unknown; the time the
    # log was last written is the best available timestamp, and the duration stays NULL.
    written_at = datetime.fromtimestamp(os.path.getmtime(log_path), UTC).replace(
        tzinfo=None
    )
    return BenchmarkOutput(
        benchmark_name=benchmark_name,
        metadata_path=metadata_path,
        log_path=log_path,
        start_time=written_at,
        end_time=written_at,
        duration=None,
    )


def run_benchmarks(
    execute: bool = True, archive_dir: Path | None = None
) -> Iterator[BenchmarkOutput]:
    """Yield each benchmark's output as soon as it is available, so it can be stored
    before the next (possibly hours long) benchmark starts."""
    base_config = _load_benchmark_config() if execute else RunnerConfig()

    for benchmark_name in _discover_benchmark_binaries():
        if execute:
            output = _execute_benchmark(benchmark_name, base_config, archive_dir)
        else:
            output = _collect_existing_output(benchmark_name)
        if output is not None:
            yield output


def _measured_rows(output: BenchmarkOutput) -> list[ParsedRow]:
    parsed = parse_log(output.log_path)
    for skipped in parsed.skipped:
        logger.warning(
            "[%s] %s:%d skipped: %s",
            output.benchmark_name,
            os.path.basename(output.log_path),
            skipped.line_number,
            skipped.reason,
        )

    rows = [row for row in parsed.rows if row.operation is not None]
    if len(rows) < len(parsed.rows):
        logger.warning(
            "[%s] %d rows without an operation name skipped",
            output.benchmark_name,
            len(parsed.rows) - len(rows),
        )
    logger.debug(
        "[%s] %d measured rows, %d lines skipped",
        output.benchmark_name,
        len(rows),
        len(parsed.skipped),
    )
    return rows


async def _get_or_create_machine(
    session: AsyncSession, machine_info: MachineInfo
) -> BenchmarkMachine:
    machine_hash = machine_info.machine_hash
    existing = await session.execute(
        select(BenchmarkMachine).where(BenchmarkMachine.machine_hash == machine_hash)
    )
    machine = existing.scalar_one_or_none()
    if machine is not None:
        return machine

    machine = BenchmarkMachine(machine_hash=machine_hash, **asdict(machine_info))
    session.add(machine)
    await session.flush()
    return machine


async def _store_run(
    session: AsyncSession,
    output: BenchmarkOutput,
    rows: Sequence[ParsedRow],
    machine_info: MachineInfo,
    run_hash: RunHash,
    commit_hash: CommitHash,
) -> bool:
    existing = await session.execute(
        select(BenchmarkRun).where(BenchmarkRun.run_hash == run_hash)
    )
    if existing.scalar_one_or_none() is not None:
        return False

    benchmark = await get_or_create(
        session, Benchmark, benchmark_name=output.benchmark_name
    )
    machine = await _get_or_create_machine(session, machine_info)
    run = BenchmarkRun(
        benchmark_id=benchmark.id,
        machine_id=machine.id,
        run_hash=run_hash,
        source_url=TNL_REPO_URL,
        source_version=commit_hash,
        start_time=output.start_time,
        end_time=output.end_time,
        duration=output.duration,
    )
    session.add(run)
    await session.flush()

    operations: dict[str, BenchmarkOperation] = {}
    for row in rows:
        operation_name = row.operation
        assert operation_name is not None
        if operation_name not in operations:
            operations[operation_name] = await get_or_create(
                session,
                BenchmarkOperation,
                benchmark_id=benchmark.id,
                operation_name=operation_name,
            )

        session.add(
            BenchmarkResult(
                operation_id=operations[operation_name].id,
                run_id=run.id,
                **asdict(row.metrics),
                extra_values=dict(row.extra_values),
                metadata_entries=[
                    BenchmarkResultMetadata(key=key, value=value)
                    for key, value in row.metadata.items()
                ],
            )
        )
    return True


async def ingest_results(output: BenchmarkOutput, commit_hash: CommitHash) -> bool:
    """Store one benchmark's run; returns whether a new run was stored."""
    name = output.benchmark_name
    rows = _measured_rows(output)
    if len(rows) == 0:
        logger.warning("[%s] No operations found, skipping", name)
        return False

    machine_info = parse_machine_info(parse_metadata(output.metadata_path))
    run_hash = compute_run_hash(
        commit_hash, machine_info.machine_hash, name, [output.log_path]
    )
    logger.debug(
        "[%s] commit=%s machine=%s (%s) run_hash=%s",
        name,
        commit_hash,
        machine_info.host_name,
        machine_info.machine_hash,
        run_hash,
    )

    try:
        async with async_session() as session, session.begin():
            stored = await _store_run(
                session, output, rows, machine_info, run_hash, commit_hash
            )
    except IntegrityError:
        logger.error("[%s] Duplicate detected (race condition)", name)
        return False

    if stored:
        logger.info("[%s] Stored %d results", name, len(rows))
    else:
        logger.warning("[%s] Run already exists, skipping", name)
    return stored


def _exit_on_sigterm(signum: int, _frame: FrameType | None) -> None:
    # The API cancels an ingest with SIGTERM. Raising here lets run_command stop the
    # benchmark's own process group before this process exits, instead of orphaning it.
    raise SystemExit(128 + signum)


async def benchmark_ingest_runner(
    prepare_sources: bool = True, execute_benchmarks: bool = True
) -> None:
    signal.signal(signal.SIGTERM, _exit_on_sigterm)
    os.makedirs(WORKSPACE_PATH, exist_ok=True)

    if not execute_benchmarks:
        logger.warning(
            "--no-rebuild: benchmarks are NOT executed. The .log/.metadata.json files "
            "on disk are ingested as they are, so the data may be stale or from an "
            "earlier commit or build. Do not use it for fresh results."
        )

    if prepare_sources:
        git_clone_or_pull()
        build_tnl()

    commit_hash = get_git_commit_hash()
    archive_dir = (
        Path(WORKSPACE_PATH)
        / "archive"
        / f"{utcnow():%Y%m%dT%H%M%SZ}-{commit_hash[:12]}"
        if execute_benchmarks
        else None
    )
    logger.info("TNL commit %s, raw output archived in %s", commit_hash, archive_dir)

    stored = skipped = 0
    for output in run_benchmarks(execute=execute_benchmarks, archive_dir=archive_dir):
        if await ingest_results(output, commit_hash):
            stored += 1
        else:
            skipped += 1

    if stored + skipped == 0:
        logger.warning("No benchmark results found")
    else:
        logger.info("Stored %d new runs, skipped %d", stored, skipped)
