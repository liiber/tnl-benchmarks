"""Store archived measurements (see measure.py) in the database.

Storing is idempotent: a run that is already in the database has the same run hash
and is skipped, so the whole archive can be stored again after every measurement.
"""

import argparse
import asyncio
import logging
import os
from collections.abc import Sequence
from pathlib import Path

from src.database import wait_for_db
from src.ingest.ingest import ARCHIVE_RUN_INFO_FILE, ingest_results, load_archive
from src.ingest.utils import WORKSPACE_PATH
from src.logs import configure_logging
from src.utils import utcnow

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Store archived benchmark runs.")
    parser.add_argument(
        "archive_dirs",
        nargs="*",
        type=Path,
        help="Archive directories to store; by default every measurement archive.",
    )
    return parser


def measurement_archives(archive_root: Path) -> list[Path]:
    # Archives written by the old all-in-one ingest have no run info; their runs
    # were stored when they were measured.
    if not archive_root.is_dir():
        return []
    return sorted(
        path.parent for path in archive_root.glob(f"*/{ARCHIVE_RUN_INFO_FILE}")
    )


async def store_archives(archive_dirs: Sequence[Path]) -> None:
    logger.info("Waiting for the database and applying migrations")
    await wait_for_db()

    stored = skipped = 0
    for archive_dir in archive_dirs:
        commit_hash, outputs = load_archive(archive_dir)
        logger.info(
            "Storing %s: %d benchmarks, TNL commit %s",
            archive_dir,
            len(outputs),
            commit_hash,
        )
        for output in outputs:
            if await ingest_results(output, commit_hash):
                stored += 1
            else:
                skipped += 1
    logger.info("Stored %d new runs, skipped %d", stored, skipped)


def main() -> None:
    args = build_parser().parse_args()
    log_file = os.path.join(
        WORKSPACE_PATH, "logs", f"store-{utcnow():%Y%m%dT%H%M%SZ}.log"
    )
    configure_logging(log_file)
    archive_dirs = args.archive_dirs or measurement_archives(
        Path(WORKSPACE_PATH) / "archive"
    )
    if not archive_dirs:
        logger.warning("No archived measurements found")
        return
    asyncio.run(store_archives(archive_dirs))


if __name__ == "__main__":
    main()
