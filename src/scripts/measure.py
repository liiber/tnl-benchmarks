"""Run the benchmarks and keep their raw output in the archive, without the database.

For Slurm jobs on compute nodes, which cannot reach the database on gp7: the archive
lies on gp7's disk (shared over NFS) and is stored in the database there later.
"""

import argparse
import json
import logging
import os
import signal
import socket

from src.ingest.ingest import (
    ARCHIVE_RUN_INFO_FILE,
    exit_on_sigterm,
    new_archive_dir,
    run_benchmarks,
)
from src.ingest.utils import (
    WORKSPACE_PATH,
    build_tnl,
    get_git_commit_hash,
    git_clone_or_pull,
)
from src.logs import configure_logging
from src.utils import utcnow

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run TNL benchmarks into the archive.")
    parser.add_argument(
        "--skip-prepare",
        action="store_true",
        help="Skip git clone/pull and build; run the already-built binaries.",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    signal.signal(signal.SIGTERM, exit_on_sigterm)
    log_file = os.path.join(
        WORKSPACE_PATH, "logs", f"measure-{utcnow():%Y%m%dT%H%M%SZ}.log"
    )
    configure_logging(log_file)
    logger.info("Measurement started, log file: %s", log_file)
    os.makedirs(WORKSPACE_PATH, exist_ok=True)

    if not args.skip_prepare:
        git_clone_or_pull()
        build_tnl()

    commit_hash = get_git_commit_hash()
    archive_dir = new_archive_dir(commit_hash)
    archive_dir.mkdir(parents=True)
    run_info = {
        "tnl_commit": commit_hash,
        "host": socket.gethostname(),
        "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
        "omp_num_threads": os.environ.get("OMP_NUM_THREADS"),
    }
    (archive_dir / ARCHIVE_RUN_INFO_FILE).write_text(json.dumps(run_info, indent=2))
    logger.info("TNL commit %s, raw output archived in %s", commit_hash, archive_dir)

    finished = sum(1 for _ in run_benchmarks(archive_dir=archive_dir))
    logger.info("Measurement finished: %d benchmarks archived", finished)


if __name__ == "__main__":
    main()
