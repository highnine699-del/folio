"""Rotating log file setup.

Technical detail goes to the log only. Never write document text, email
bodies, PINs or tokens to the log.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config import AppConfig

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def setup_logging(config: AppConfig, level: int = logging.INFO) -> logging.Logger:
    """Attach a rotating file handler to the Folio logger (idempotent)."""
    config.ensure_dirs()
    logger = logging.getLogger("folio")
    logger.setLevel(level)
    target = str(config.log_path)
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler) and handler.baseFilename == target:
            return logger
    handler = RotatingFileHandler(target, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    logger.propagate = False
    return logger
