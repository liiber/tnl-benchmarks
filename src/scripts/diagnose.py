"""Print the state of the deployment in one go, to be pasted into a bug report.

Usage: python -m src.scripts.diagnose  (inside the ingest or api container)
Every section is independent: a failing one prints its error and the rest still run.
"""

import asyncio
import os
import platform
import shutil
import subprocess
from collections.abc import Callable, Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import desc, func, select, text

import src.models  # noqa: F401 — registers every table on Base.metadata
from src.database import Base, async_engine, async_session
from src.environment import ENV
from src.ingest.ingest import (
    TNL_BENCHMARKS_BUILD_OUTPUT_DIR,
    TNL_RUNNER_SCRIPT,
    _discover_benchmark_binaries,
    _load_benchmark_config,
)
from src.ingest.utils import TNL_REPO_PATH, WORKSPACE_PATH
from src.models.benchmarks import Benchmark, BenchmarkMachine, BenchmarkRun

_SECRET_SETTINGS = {"DB_PASSWORD", "INGEST_TRIGGER_TOKEN"}
_PACKAGES = ("fastapi", "sqlalchemy", "alembic", "asyncpg", "pydantic", "uvicorn")


def _command_output(command: Sequence[str], cwd: str | None = None) -> str:
    if shutil.which(command[0]) is None:
        return f"{command[0]} not found"
    result = subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, timeout=30, check=False
    )
    output = (result.stdout or result.stderr).strip()
    return output if result.returncode == 0 else f"exit {result.returncode}: {output}"


def _package_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "not installed"


def _application() -> list[str]:
    return [
        f"tnl-benchmarks commit: {_command_output(['git', 'rev-parse', 'HEAD'])}",
        f"python: {platform.python_version()}",
        *(f"{name}: {_package_version(name)}" for name in _PACKAGES),
    ]


def _settings() -> list[str]:
    return [
        f"{key}={'***' if key in _SECRET_SETTINGS and value else value}"
        for key, value in sorted(ENV.model_dump().items())
    ]


def _tnl() -> list[str]:
    lines = [
        f"repository: {TNL_REPO_PATH} (exists: {os.path.isdir(TNL_REPO_PATH)})",
        "commit: "
        + _command_output(["git", "log", "-1", "--format=%H %cI %s"], TNL_REPO_PATH),
        f"runner: {TNL_RUNNER_SCRIPT} (exists: {os.path.isfile(TNL_RUNNER_SCRIPT)})",
        f"uv: {_command_output(['uv', '--version'])}",
        f"benchmarks.toml: {len(_load_benchmark_config().benchmarks)} entries, valid",
        f"build/bin: {TNL_BENCHMARKS_BUILD_OUTPUT_DIR}",
    ]
    selected = _discover_benchmark_binaries()
    lines.append(f"selected benchmarks ({len(selected)}): {', '.join(selected)}")
    return lines


def _machine() -> list[str]:
    load_1, load_5, load_15 = os.getloadavg()
    return [
        f"host: {platform.node()} · {platform.platform()}",
        f"cpus: {os.cpu_count()} · load average: {load_1:.2f} {load_5:.2f} {load_15:.2f}",
        "gpu: "
        + _command_output(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.used,utilization.gpu",
                "--format=csv,noheader",
            ]
        ),
    ]


async def _database_lines() -> list[str]:
    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    lines = [f"url: {ENV.DB_HOST}:{ENV.DB_PORT}/{ENV.DB_NAME}"]
    try:
        async with async_session() as session:
            migrated = (
                await session.execute(text("SELECT to_regclass('alembic_version')"))
            ).scalar_one()
            if migrated is None:
                lines.append(
                    f"migration: none, the database is not migrated (head: {head})"
                )
                return lines
            current = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one_or_none()
            lines.append(f"migration: {current} (head: {head})")
            for table in Base.metadata.sorted_tables:
                count = (
                    await session.execute(select(func.count()).select_from(table))
                ).scalar_one()
                lines.append(f"rows in {table.name}: {count}")
            latest_runs = await session.execute(
                select(
                    BenchmarkRun.id,
                    Benchmark.benchmark_name,
                    BenchmarkMachine.host_name,
                    BenchmarkRun.source_version,
                    BenchmarkRun.start_time,
                    BenchmarkRun.duration,
                )
                .join(Benchmark, BenchmarkRun.benchmark_id == Benchmark.id)
                .join(BenchmarkMachine, BenchmarkRun.machine_id == BenchmarkMachine.id)
                .order_by(desc(BenchmarkRun.id))
                .limit(5)
            )
            lines.append("latest runs:")
            lines.extend(
                f"  #{run_id} {name} on {host} · commit {commit[:12]} · "
                f"{started:%Y-%m-%d %H:%M} · {duration} s"
                for run_id, name, host, commit, started, duration in latest_runs
            )
    finally:
        await async_engine.dispose()
    return lines


def _database() -> list[str]:
    return asyncio.run(_database_lines())


def _files() -> list[str]:
    logs = sorted(Path(WORKSPACE_PATH, "logs").glob("ingest-*.log"))[-5:]
    archives = sorted(Path(WORKSPACE_PATH, "archive").glob("*"))
    return [
        "latest ingest logs:",
        *(f"  {log} ({log.stat().st_size} B)" for log in logs),
        f"archived runs: {len(archives)}"
        + (f", latest {archives[-1].name}" if archives else ""),
    ]


SECTIONS: dict[str, Callable[[], list[str]]] = {
    "application": _application,
    "settings": _settings,
    "TNL": _tnl,
    "machine": _machine,
    "database": _database,
    "files": _files,
}


def main() -> None:
    for title, section in SECTIONS.items():
        print(f"== {title} ==")
        try:
            lines = section()
        except Exception as exc:
            lines = [f"ERROR {exc.__class__.__name__}: {exc}"]
        print("\n".join(lines), end="\n\n")


if __name__ == "__main__":
    main()
