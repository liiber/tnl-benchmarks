import logging
import os
import time

from src.environment import ENV

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def configure_logging(log_file: str | None = None) -> None:
    """Log to stderr and, when given, to a file; the level comes from LOG_LEVEL."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        handlers.append(logging.FileHandler(log_file))

    formatter = logging.Formatter(_FORMAT, datefmt="%Y-%m-%dT%H:%M:%SZ")
    formatter.converter = time.gmtime
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=ENV.LOG_LEVEL, handlers=handlers, force=True)
    # Its DEBUG messages (the event loop's selector) say nothing about our runs.
    logging.getLogger("asyncio").setLevel(logging.WARNING)
