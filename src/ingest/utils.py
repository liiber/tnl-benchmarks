import contextlib
import hashlib
import logging
import os
import signal
import subprocess
from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import Base
from src.environment import ENV
from src.ingest.converters import Scalar
from src.types import CommitHash, MachineHash, RunHash

WORKSPACE_PATH = ENV.WORKSPACE_PATH
TNL_REPO_DIR = "tnl"
TNL_REPO_PATH = f"{WORKSPACE_PATH}/{TNL_REPO_DIR}"
TNL_REPO_URL = ENV.TNL_REPO_URL

logger = logging.getLogger(__name__)


def run_command(
    cmd: Sequence[str],
    cwd: str | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    # The command gets its own process group, so that a timeout or an interrupt stops
    # the whole tree (e.g. uv -> TNL's runner -> benchmark), not only its root.
    logger.debug("Running %s (cwd: %s, timeout: %s)", " ".join(cmd), cwd, timeout)
    process = subprocess.Popen(cmd, cwd=cwd, env=env, process_group=0)
    try:
        return_code = process.wait(timeout=timeout)
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise
    logger.debug("Exit code %d: %s", return_code, cmd[0])
    if return_code != 0:
        raise subprocess.CalledProcessError(return_code, cmd)


def git_clone_or_pull() -> None:
    if not os.path.isdir(TNL_REPO_PATH):
        logger.info("Cloning TNL from %s", TNL_REPO_URL)
        run_command(["git", "clone", TNL_REPO_URL, TNL_REPO_PATH], cwd=WORKSPACE_PATH)
    else:
        logger.info("Pulling the latest TNL changes")
        run_command(["git", "pull"], cwd=TNL_REPO_PATH)


def get_git_commit_hash() -> CommitHash:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=TNL_REPO_PATH,
        capture_output=True,
        text=True,
        check=True,
    )
    return CommitHash(result.stdout.strip())


def _write_tnl_env() -> None:
    def to_on_off(value: bool) -> str:
        return "ON" if value else "OFF"

    lines = [
        "BUILD_DIR=build",
        f"CMAKE_BUILD_TYPE={ENV.TNL_CMAKE_BUILD_TYPE}",
        f"TNL_USE_CUDA={to_on_off(ENV.TNL_USE_CUDA)}",
        f"TNL_USE_HIP={to_on_off(ENV.TNL_USE_HIP)}",
        f"TNL_USE_OPENMP={to_on_off(ENV.TNL_USE_OPENMP)}",
        f"TNL_USE_MPI={to_on_off(ENV.TNL_USE_MPI)}",
    ]
    logger.debug("TNL build settings: %s", lines)
    with open(f"{TNL_REPO_PATH}/.env", "w") as f:
        f.write("\n".join(lines) + "\n")


def build_tnl() -> None:
    _write_tnl_env()
    # Strip our app-level TNL_* and CMAKE_* vars so they don't leak into cmake
    # via just's `set` command — just reads cmake config from the .env file we wrote
    clean_env = {
        k: v for k, v in os.environ.items() if not k.startswith(("TNL_", "CMAKE_"))
    }
    logger.info("Configuring the TNL build")
    run_command(["just", "configure"], cwd=TNL_REPO_PATH, env=clean_env)
    logger.info("Building target %s", ENV.TNL_BUILD_TARGET)
    run_command(
        ["just", "build", ENV.TNL_BUILD_TARGET], cwd=TNL_REPO_PATH, env=clean_env
    )
    logger.info("Build completed")


def compute_run_hash(
    commit_hash: CommitHash,
    machine_hash: MachineHash,
    benchmark_name: str,
    log_paths: Sequence[str],
) -> RunHash:
    """Identify a run by what it measured: re-ingesting the same log files yields the
    same hash, while running the same commit again produces new logs and a new run."""
    digest = hashlib.sha256(f"{commit_hash}:{machine_hash}:{benchmark_name}".encode())
    for log_path in sorted(log_paths):
        with open(log_path, "rb") as log_file:
            digest.update(hashlib.sha256(log_file.read()).digest())
    return RunHash(digest.hexdigest())


async def get_or_create[M: Base](
    session: AsyncSession,
    model: type[M],
    **kwargs: Scalar,
) -> M:
    result = await session.execute(select(model).filter_by(**kwargs))
    instance = result.scalar_one_or_none()

    if instance is not None:
        return instance

    instance = model(**kwargs)
    session.add(instance)
    await session.flush()
    return instance
