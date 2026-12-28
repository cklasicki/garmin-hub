"""Only fixed operational metadata is written; never log requests or payloads."""

from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path

from .private_files import private_dir, private_open


class PrivateRotatingHandler(logging.handlers.RotatingFileHandler):
    def _open(self):
        fd = private_open(Path(self.baseFilename), os.O_CREAT | os.O_APPEND | os.O_WRONLY)
        return os.fdopen(fd, "a", encoding="utf-8")


def default_log_path() -> Path:
    return Path.home() / ".local" / "state" / "garmin-training-data-hub" / "client.log"


def operational_logger(path: Path | None = None) -> logging.Logger:
    path = path or default_log_path()
    private_dir(path.parent)
    logger = logging.Logger("garmin_hub.operations", logging.INFO)
    logger.propagate = False
    handler = PrivateRotatingHandler(path, maxBytes=256 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)sZ %(levelname)s %(message)s"))
    # Use UTC timestamps without changing global logging configuration.
    import time
    handler.formatter.converter = time.gmtime
    logger.addHandler(handler)
    return logger
