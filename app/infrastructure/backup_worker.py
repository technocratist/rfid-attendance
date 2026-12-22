"""Non-interactive backup worker: no RFID input/output or business DB writes."""
import threading
from datetime import datetime, timezone

from app.services.backup_service import BackupBusy, BackupCancelled, create_snapshot


class BackupWorker:
    def __init__(self, db, backup_dir, interval_minutes, keep, logger):
        if type(interval_minutes) is not int or not 1 <= interval_minutes <= 10080:
            raise ValueError("Backup interval must be a positive integer")
        if type(keep) is not int or not 1 <= keep <= 10000:
            raise ValueError("Backup keep count must be a positive integer")
        self.db = db
        self.backup_dir = backup_dir
        self.interval = interval_minutes * 60
        self.keep = keep
        self.logger = logger
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is not None:
            raise RuntimeError("Backup worker already started")
        thread = threading.Thread(target=self._loop, name="rfid-backup", daemon=True)
        thread.start()
        self.thread = thread

    def _loop(self):
        # Startup check, then periodic attempts (monotonic Event.wait).
        while not self.stop_event.is_set():
            retry = False
            wait = self.interval
            try:
                result = create_snapshot(self.db, self.backup_dir, keep=self.keep,
                                         min_age_seconds=self.interval,
                                         cancel=self.stop_event.is_set)
                if result.created:
                    self.logger.info("BACKUP_OK id=%s bytes=%d removed=%d",
                                     result.snapshot.folder.name, result.snapshot.size_bytes,
                                     result.removed)
                    if result.retention_errors:
                        self.logger.warning("BACKUP_RETENTION_WARNING count=%d",
                                            result.retention_errors)
                else:
                    age = (datetime.now(timezone.utc) -
                           datetime.fromisoformat(result.snapshot.created_at)).total_seconds()
                    wait = max(1, min(self.interval, self.interval - age))
                    self.logger.info("BACKUP_RECENT")
            except BackupBusy:
                retry = True
                self.logger.warning("BACKUP_BUSY")
            except BackupCancelled:
                if not self.stop_event.is_set():
                    retry = True
                    self.logger.error("BACKUP_TIMEOUT")
            except Exception as exc:
                retry = True
                # No DB path, exception text, UID or employee data in logs.
                self.logger.error("BACKUP_FAILED exception=%s", type(exc).__name__)
            # Retry failures in five minutes, without stopping attendance.
            self.stop_event.wait(min(300, self.interval) if retry else wait)

    def close(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=8)
            if self.thread.is_alive():
                self.logger.warning("BACKUP_SHUTDOWN_PENDING")
