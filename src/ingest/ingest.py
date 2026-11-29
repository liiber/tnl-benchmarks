import json
import os
import shlex
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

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
BENCHMARK_ARGS_FILE = "benchmark-args.json"


@dataclass(frozen=True, slots=True)
class BenchmarkOutput:
    benchmark_name: str
    metadata_path: str
    log_path: str
    start_time: datetime
    end_time: datetime
    duration: float | None


def _resolve_path_argument(argument: str, base_dir: str) -> str:
    # Benchmarks run with cwd=build/bin, so paths relative to this project break.
    if argument.startswith(("./", "../")):
        return os.path.normpath(os.path.join(base_dir, argument))
    return argument


def _load_benchmark_args() -> dict[str, list[str]]:
    if not os.path.exists(BENCHMARK_ARGS_FILE):
        raise FileNotFoundError(
            f"{BENCHMARK_ARGS_FILE} not found in {os.getcwd()}; "
            "without it every benchmark would silently run with TNL defaults."
        )
    with open(BENCHMARK_ARGS_FILE) as f:
        raw = json.load(f)
    base_dir = os.path.dirname(os.path.abspath(BENCHMARK_ARGS_FILE))
    return {
        name: [_resolve_path_argument(arg, base_dir) for arg in shlex.split(args)]
        for name, args in raw.items()
    }


def _discover_benchmark_binaries() -> list[tuple[str, str]]:
    binaries: list[tuple[str, str]] = []
    for root, _dirs, files in os.walk(TNL_BENCHMARKS_BUILD_OUTPUT_DIR):
        for file in sorted(files):
            if not file.startswith(ENV.TNL_BENCHMARK_NAMING_PATTERN):
                continue
            if file.endswith(BENCHMARK_METADATA_FILE_SUFFIX) or file.endswith(
                BENCHMARK_LOG_FILE_SUFFIX
            ):
                continue
            binaries.append((root, file))
    return binaries


def _output_paths(directory: str, benchmark_name: str) -> tuple[str, str] | None:
    metadata = os.path.join(
        directory, f"{benchmark_name}{BENCHMARK_METADATA_FILE_SUFFIX}"
    )
    log = os.path.join(directory, f"{benchmark_name}{BENCHMARK_LOG_FILE_SUFFIX}")
    if not os.path.exists(metadata) or not os.path.exists(log):
        Logger.warning(f">> Missing output files for {benchmark_name}, skipping")
        return None
    return metadata, log


def _execute_benchmark(
    directory: str, benchmark_name: str, args: Sequence[str]
) -> BenchmarkOutput | None:
    timeout = ENV.TNL_BENCHMARK_TIMEOUT_SECONDS
    timeout_str = f" (timeout={timeout}s)" if timeout else ""
    Logger.info(f">> Running: {benchmark_name}{timeout_str}")

    start_time = utcnow()
    try:
        run_command(
            [os.path.join(directory, benchmark_name), *args],
            cwd=directory,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        Logger.warning(f">> Timed out after {timeout}s: {benchmark_name}, skipping")
        return None
    except Exception as exc:
        Logger.error(f">> Failed: {benchmark_name}: {exc}")
        return None
    end_time = utcnow()

    paths = _output_paths(directory, benchmark_name)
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


def _collect_existing_output(
    directory: str, benchmark_name: str
) -> BenchmarkOutput | None:
    Logger.info(f">> Collecting existing results: {benchmark_name}")
    paths = _output_paths(directory, benchmark_name)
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
    per_benchmark_args = _load_benchmark_args() if execute else {}

    for directory, benchmark_name in _discover_benchmark_binaries():
        if execute:
            output = _execute_benchmark(
                directory, benchmark_name, per_benchmark_args.get(benchmark_name, [])
            )
        else:
            output = _collect_existing_output(directory, benchmark_name)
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


async def benchmark_ingest_runner(
    prepare_sources: bool = True, execute_benchmarks: bool = True
) -> None:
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
