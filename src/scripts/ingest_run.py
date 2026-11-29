import argparse
import asyncio
import logging
import os

from src.database import wait_for_db
from src.ingest.ingest import benchmark_ingest_runner
from src.ingest.utils import WORKSPACE_PATH
from src.logs import configure_logging
from src.utils import utcnow

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TNL benchmark ingest pipeline.")
    parser.add_argument(
        "--skip-prepare",
        action="store_true",
        help="Skip git clone/pull and build; run the already-built binaries.",
    )
    parser.add_argument(
        "--no-rebuild",
        action="store_true",
        help=(
            "Ingest the .log/.metadata.json files already on disk WITHOUT building "
            "or running benchmarks. Fast, but the data may be stale."
        ),
    )
    return parser


async def run_ingest(skip_prepare: bool, no_rebuild: bool) -> None:
    logger.info("Waiting for the database and applying migrations")
    await wait_for_db()
    await benchmark_ingest_runner(
        prepare_sources=not (skip_prepare or no_rebuild),
        execute_benchmarks=not no_rebuild,
    )


def main() -> None:
    args = build_parser().parse_args()
    log_file = os.path.join(
        WORKSPACE_PATH, "logs", f"ingest-{utcnow():%Y%m%dT%H%M%SZ}.log"
    )
    configure_logging(log_file)
    logger.info("Ingest started, log file: %s", log_file)
    asyncio.run(run_ingest(skip_prepare=args.skip_prepare, no_rebuild=args.no_rebuild))
    logger.info("Ingest finished")


if __name__ == "__main__":
    main()
