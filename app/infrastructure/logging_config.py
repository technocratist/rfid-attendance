"""Local rotating operational logs. Configure only this application's logger."""
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys

from app.infrastructure.system_clock import KST

LOGGER_NAME = "rfid_attendance"
DEFAULT_LOG_DIR = Path(__file__).resolve().parents[2] / "logs"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3


class KSTFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, KST).isoformat(timespec="milliseconds")


class SafeRotatingFileHandler(RotatingFileHandler):
    """Warn once per handler if runtime file writes fail; never retry attendance."""
    def __init__(self, *args, **kwargs):
        self.write_failed = False
        super().__init__(*args, **kwargs)

    def handleError(self, record):
        if not self.write_failed:
            self.write_failed = True
            try:
                print("경고: 시스템 로그 기록 실패. 디스크 공간과 권한을 확인하세요.",
                      file=sys.stderr)
            except Exception:
                pass


def get_logger():
    logger = logging.getLogger(LOGGER_NAME)
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def close_logging(logger=None):
    logger = logger if logger is not None else get_logger()
    for handler in list(logger.handlers):
        if getattr(handler, "_rfid_owned", False):
            logger.removeHandler(handler)
            handler.close()
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())


def configure_logging(log_dir=DEFAULT_LOG_DIR, *, max_bytes=MAX_BYTES, backup_count=BACKUP_COUNT):
    """Open both UTF-8 files at startup; fail before DB operations if either cannot open."""
    if type(max_bytes) is not int or max_bytes <= 0 or type(backup_count) is not int or backup_count <= 0:
        raise ValueError("Invalid rotation configuration")
    folder = Path(log_dir)
    folder.mkdir(parents=True, exist_ok=True)
    logger = get_logger()
    close_logging(logger)
    formatter = KSTFormatter("%(asctime)s | %(levelname)-8s | pid=%(process)d | %(message)s")
    handlers = []
    try:
        for filename, level in (("attendance.log", logging.INFO), ("error.log", logging.ERROR)):
            h = SafeRotatingFileHandler(folder / filename, maxBytes=max_bytes,
                                        backupCount=backup_count, encoding="utf-8",
                                        errors="backslashreplace", delay=False)
            h._rfid_owned = True
            h.setLevel(level)
            h.setFormatter(formatter)
            handlers.append(h)
    except Exception:
        for handler in handlers:
            handler.close()
        raise
    logger.setLevel(logging.INFO)
    for h in handlers:
        logger.addHandler(h)
    return logger
