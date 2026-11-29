import contextlib
import json
import os
import signal
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from types import FrameType
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import async_session
from src.environment import ENV
from src.ingest.mappers import MachineInfo, parse_machine_info
from src.ingest.parsers import ParsedRow, parse_log, parse_metadata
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
from src.utils import Logger, utcnow

TNL_BENCHMARKS_BUILD_OUTPUT_DIR = f"{TNL_REPO_PATH}/build/bin"
BENCHMARK_METADATA_FILE_SUFFIX = ".metadata.json"
BENCHMARK_LOG_FILE_SUFFIX = ".log"
BENCHMARK_CONFIG_FILE = "benchmarks.toml"
TNL_BENCHMARK_PREFIX = "tnl-benchmark-"
TNL_RUNNER_SCRIPT = f"{TNL_REPO_PATH}/src/Tools/tnl-run-benchmarks.py"


@dataclass(frozen=True, slots=True)
class BenchmarkOutput:
    benchmark_name: str
    metadata_path: str
    log_path: str
    start_time: datetime
    end_time: datetime
    duration: float | None


def _load_benchmark_config() -> dict[str, Any]:
    if not os.path.exists(BENCHMARK_CONFIG_FILE):
        raise FileNotFoundError(
            f"{BENCHMARK_CONFIG_FILE} not found in {os.getcwd()}; "
            "without it every benchmark would silently run with TNL defaults."
        )
    with open(BENCHMARK_CONFIG_FILE, "rb") as f:
        return tomllib.load(f)


def _runner_config(
    base_config: Mapping[str, Any], runner_name: str, log_path: str
) -> dict[str, Any]:
    # Only the selected benchmark's entry: the runner warns about every configured
    # benchmark that was not built, even when it runs just one of them.
    benchmark = base_config.get("benchmarks", {}).get(runner_name, {})
    benchmarks = {runner_name: {**benchmark, "log_file": log_path}}
    return {
        **base_config,
        "common": {
            **base_config.get("common", {}),
            "bin_dir": TNL_BENCHMARKS_BUILD_OUTPUT_DIR,
            "output_mode": "overwrite",
        },
        "benchmarks": benchmarks,
    }


def _discover_benchmark_binaries() -> list[str]:
    if not os.path.isdir(TNL_BENCHMARKS_BUILD_OUTPUT_DIR):
        return []
    return sorted(
        entry.name
        for entry in os.scandir(TNL_BENCHMARKS_BUILD_OUTPUT_DIR)
        if entry.name.startswith(ENV.TNL_BENCHMARK_NAMING_PATTERN)
        and entry.is_file()
        and os.access(entry.path, os.X_OK)
    )


def _output_file_paths(benchmark_name: str) -> tuple[str, str]:
    directory = TNL_BENCHMARKS_BUILD_OUTPUT_DIR
    return (
        os.path.join(directory, f"{benchmark_name}{BENCHMARK_METADATA_FILE_SUFFIX}"),
        os.path.join(directory, f"{benchmark_name}{BENCHMARK_LOG_FILE_SUFFIX}"),
    )


def _existing_output_paths(benchmark_name: str) -> tuple[str, str] | None:
    metadata_path, log_path = _output_file_paths(benchmark_name)
    if not os.path.exists(metadata_path) or not os.path.exists(log_path):
        Logger.warning(f">> Missing output files for {benchmark_name}, skipping")
        return None
    return metadata_path, log_path


def _run_with_tnl_runner(
    benchmark_name: str, base_config: Mapping[str, Any], log_path: str
) -> None:
    runner_name = benchmark_name.removeprefix(TNL_BENCHMARK_PREFIX)
    with tempfile.TemporaryDirectory() as config_dir:
        # JSON is valid YAML, which the runner reads without us depending on PyYAML.
        config_path = os.path.join(config_dir, "benchmarks.yaml")
        with open(config_path, "w") as config_file:
            json.dump(_runner_config(base_config, runner_name, log_path), config_file)
        run_command(
            [
                "uv",
                "run",
                "--script",
                TNL_RUNNER_SCRIPT,
                "--config",
                config_path,
                "--benchmark",
                runner_name,
                "--continue-on-error",
            ],
            timeout=ENV.TNL_BENCHMARK_TIMEOUT_SECONDS,
        )


def _execute_benchmark(
    benchmark_name: str, base_config: Mapping[str, Any]
) -> BenchmarkOutput | None:
    timeout = ENV.TNL_BENCHMARK_TIMEOUT_SECONDS
    timeout_str = f" (timeout={timeout}s)" if timeout else ""
    Logger.info(f">> Running: {benchmark_name}{timeout_str}")

    # A benchmark that is skipped or crashes before writing would otherwise leave the
    # output of an earlier run behind, which would then be stored as a new run.
    for stale_path in _output_file_paths(benchmark_name):
        with contextlib.suppress(FileNotFoundError):
            os.remove(stale_path)

    _, log_path = _output_file_paths(benchmark_name)
    start_time = utcnow()
    try:
        _run_with_tnl_runner(benchmark_name, base_config, log_path)
    except subprocess.TimeoutExpired:
        Logger.warning(f">> Timed out after {timeout}s: {benchmark_name}, skipping")
        return None
    except Exception as exc:
        Logger.error(f">> Failed: {benchmark_name}: {exc}")
        return None
    end_time = utcnow()

    paths = _existing_output_paths(benchmark_name)
    if paths is None:
        return None
    metadata_path, log_path = paths
    return BenchmarkOutput(
        benchmark_name=benchmark_name,
        metadata_path=metadata_path,
        log_path=log_path,
        start_time=start_time,
        end_time=end_time,
        duration=(end_time - start_time).total_seconds(),
    )


def _collect_existing_output(benchmark_name: str) -> BenchmarkOutput | None:
    Logger.info(f">> Collecting existing results: {benchmark_name}")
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


def run_benchmarks(execute: bool = True) -> Iterator[BenchmarkOutput]:
    """Yield each benchmark's output as soon as it is available, so it can be stored
    before the next (possibly hours long) benchmark starts."""
    base_config = _load_benchmark_config() if execute else {}

    for benchmark_name in _discover_benchmark_binaries():
        if execute:
            output = _execute_benchmark(benchmark_name, base_config)
        else:
            output = _collect_existing_output(benchmark_name)
        if output is not None:
            yield output


def _measured_rows(output: BenchmarkOutput) -> list[ParsedRow]:
    parsed = parse_log(output.log_path)
    for skipped in parsed.skipped:
        Logger.warning(
            f">> [{output.benchmark_name}] {os.path.basename(output.log_path)}"
            f":{skipped.line_number} skipped: {skipped.reason}"
        )

    rows = [row for row in parsed.rows if row.operation is not None]
    if len(rows) < len(parsed.rows):
        Logger.warning(
            f">> [{output.benchmark_name}] {len(parsed.rows) - len(rows)} rows "
            "without an operation name skipped"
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


async def ingest_results(output: BenchmarkOutput, commit_hash: CommitHash) -> None:
    name = output.benchmark_name
    rows = _measured_rows(output)
    if len(rows) == 0:
        Logger.warning(f">> [{name}] No operations found, skipping")
        return

    machine_info = parse_machine_info(parse_metadata(output.metadata_path))
    run_hash = compute_run_hash(
        commit_hash, machine_info.machine_hash, name, [output.log_path]
    )
    Logger.info(f">> [{name}] commit={commit_hash[:8]} run_hash={run_hash[:8]}")

    try:
        async with async_session() as session, session.begin():
            stored = await _store_run(
                session, output, rows, machine_info, run_hash, commit_hash
            )
    except IntegrityError:
        Logger.error(f">> [{name}] Duplicate detected (race condition)")
        return

    if stored:
        Logger.success(f">> [{name}] Ingest completed")
    else:
        Logger.warning(f">> [{name}] Run already exists, skipping")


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
        Logger.error("=" * 64)
        Logger.error(">> DANGER: running in --no-rebuild mode.")
        Logger.error(">> Benchmarks are NOT executed. Existing .log/.metadata.json")
        Logger.error(">> files on disk are ingested as-is, so the data may be STALE")
        Logger.error(
            ">> or from a previous commit/build. Do NOT use for fresh results."
        )
        Logger.error("=" * 64)

    if prepare_sources:
        git_clone_or_pull()
        build_tnl()

    commit_hash = get_git_commit_hash()
    ingested_any = False
    for output in run_benchmarks(execute=execute_benchmarks):
        await ingest_results(output, commit_hash)
        ingested_any = True

    if not ingested_any:
        Logger.warning(">> No benchmark results found")
