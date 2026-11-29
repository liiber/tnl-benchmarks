import logging

from src.database import _run_migrations_sync


def test_running_migrations_keeps_the_application_logging(
    empty_database: None,
) -> None:
    root = logging.getLogger()
    handlers_before = list(root.handlers)
    application_logger = logging.getLogger("src.ingest.ingest")
    application_logger.disabled = False

    _run_migrations_sync()

    assert root.handlers == handlers_before
    assert not application_logger.disabled
