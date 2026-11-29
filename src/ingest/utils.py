import hashlib
import json
import os
import subprocess
from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import Base
from src.environment import ENV
from src.ingest.converters import Scalar
from src.utils import Logger

WORKSPACE_PATH = ENV.WORKSPACE_PATH
TNL_REPO_DIR = "tnl"
TNL_REPO_PATH = f"{WORKSPACE_PATH}/{TNL_REPO_DIR}"
TNL_REPO_URL = ENV.TNL_REPO_URL


def run_command(
    cmd: Sequence[str],
    cwd: str | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    subprocess.run(cmd, check=True, cwd=cwd, timeout=timeout, env=env)


def git_clone_or_pull() -> None:
    if not os.path.isdir(TNL_REPO_PATH):
        Logger.info(">> Cloning TNL repository...")
        run_command(["git", "clone", TNL_REPO_URL, TNL_REPO_PATH], cwd=WORKSPACE_PATH)
        Logger.success(">> Repository cloned")
    else:
        Logger.info(">> Pulling latest changes...")
        run_command(["git", "pull"], cwd=TNL_REPO_PATH)
        Logger.success(">> Repository updated")


def get_git_commit_hash() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=TNL_REPO_PATH,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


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
    with open(f"{TNL_REPO_PATH}/.env", "w") as f:
        f.write("\n".join(lines) + "\n")


def build_tnl() -> None:
    _write_tnl_env()
    # Strip our app-level TNL_* and CMAKE_* vars so they don't leak into cmake
    # via just's `set` command — just reads cmake config from the .env file we wrote
    clean_env = {
        k: v for k, v in os.environ.items() if not k.startswith(("TNL_", "CMAKE_"))
    }
    Logger.info(">> Configuring build...")
    run_command(["just", "configure"], cwd=TNL_REPO_PATH, env=clean_env)
    Logger.info(f">> Building target: {ENV.TNL_BUILD_TARGET}...")
    run_command(
        ["just", "build", ENV.TNL_BUILD_TARGET], cwd=TNL_REPO_PATH, env=clean_env
    )
    Logger.success(">> Build completed")


def compute_machine_hash(machine_fields: Mapping[str, Scalar]) -> str:
    # Must stay identical to _machine_hash in alembic/versions/0002_lossless_values.py.
    identity = [
        machine_fields["cpu_model_name"],
        machine_fields["cpu_cores"],
        machine_fields["gpu_name"],
        machine_fields["gpu_cuda_cores"],
        machine_fields["host_name"],
    ]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def compute_run_hash(
    commit_hash: str,
    machine_hash: str,
    benchmark_name: str,
    log_paths: Sequence[str],
) -> str:
    """Identify a run by what it measured: re-ingesting the same log files yields the
    same hash, while running the same commit again produces new logs and a new run."""
    digest = hashlib.sha256(f"{commit_hash}:{machine_hash}:{benchmark_name}".encode())
    for log_path in sorted(log_paths):
        with open(log_path, "rb") as log_file:
            digest.update(hashlib.sha256(log_file.read()).digest())
    return digest.hexdigest()


async def get_or_create[M: Base](
    session: AsyncSession,
    model: type[M],
    defaults: Mapping[str, Scalar] | None = None,
    **kwargs: Scalar,
) -> M:
    result = await session.execute(select(model).filter_by(**kwargs))
    instance = result.scalar_one_or_none()

    if instance:
        return instance

    params = {**kwargs}
    if defaults:
        params.update(defaults)

    instance = model(**params)
    session.add(instance)
    await session.flush()
    return instance
