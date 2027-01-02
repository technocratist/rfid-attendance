"""GUI operational services: logging, clock/backup status, shared audio.

All window updates happen through poll() on the Tk thread.
"""
from contextlib import contextmanager
from threading import Lock

from app.cli.error_handler import classify_error, log_error, log_result
from app.infrastructure.backup_worker import BackupWorker
from app.infrastructure.embedded_alert_worker import EmbeddedAlertWorker
from app.infrastructure.logging_config import configure_logging, close_logging
from app.employee_gui.operational_feedback import OperationalFeedback


class LoggingInitError(RuntimeError):
    pass


BACKUP_LABELS = {
    "WAITING": ("대기 중", None),
    "RUNNING": ("진행 중", None),
    "OK": ("정상", ("자동 백업 완료", "info")),
    "RECENT": ("최근 백업 정상", ("최근 유효한 백업 확인", "info")),
    "RETENTION_WARNING": ("보존 경고", ("백업 완료 · 이전 백업 정리 오류", "warning")),
    "BUSY": ("잠김 · 재시도", ("자동 백업 사용 중 · 재시도 예정", "warning")),
    "TIMEOUT": ("시간 초과 · 재시도", ("자동 백업 시간 초과 · 재시도 예정", "warning")),
    "FAILED": ("실패 · 재시도", ("자동 백업 실패 · 관리자 확인 필요", "warning")),
    "START_FAILED": ("시작 실패", ("자동 백업 시작 실패 · 관리자 확인 필요", "warning")),
    "OFF": ("OFF", ("자동 백업 비활성화", "warning")),
}


class GuiOperations:
    def __init__(self, config, *, sound=True, backup=True, backup_factory=BackupWorker,
                 audio_factory=OperationalFeedback):
        self.config, self.backup_enabled, self.backup_factory = config, backup, backup_factory
        self.alerts = EmbeddedAlertWorker()
        self.logger = self.backup_worker = None
        self._lock = Lock()
        self._backup_state = "WAITING" if backup else "OFF"
        self._last_backup = self._last_status = None
        self._log_problem = False
        self._log_warned = False
        self.db_ready = self.db_failed = self.clock_hold = False
        self.exit_code = 1
        self.audio = audio_factory(enabled=sound, warning=self._sound_warning)

    def _try_log(self, callback):
        """File logger failures must never change a stored attendance result."""
        if self.logger is None:
            return
        try:
            callback(self.logger)
        except Exception:
            with self._lock:
                self._log_problem = True

    def info(self, message, *args):
        self._try_log(lambda logger: logger.info(message, *args))

    def warning(self, message, *args):
        self._try_log(lambda logger: logger.warning(message, *args))

    def _sound_warning(self, code):
        self.warning("%s frontend=GUI", code)

    def skipped(self, scan_no, reason):
        self.warning("TAG_SKIPPED scan=%d reason=%s", scan_no, reason)

    def committed(self, result, scan_no):
        self._try_log(lambda logger: log_result(logger, result, scan_no))
        if result.clock_quality == "SUSPECT" and not self.clock_hold:
            self.alerts.stop()
            self.clock_hold = True
            self.warning("CLOCK_HOLD_ACTIVE")

    def failure(self, exc, *, phase, scan_no=0, committed=None, event_id=None):
        self._try_log(lambda logger: log_error(logger, exc, phase=phase, scan_no=scan_no,
                                               committed=committed, event_id=event_id))
        return classify_error(exc, phase=phase)

    @contextmanager
    def logging_scope(self):
        try:
            self.logger = configure_logging(self.config.logs)
        except (OSError, ValueError) as exc:
            raise LoggingInitError("LOG_INIT_ERROR") from exc
        self.info("APP_START step=16.3.6 frontend=GUI")
        try:
            yield
        except BaseException as exc:
            self.exit_code = 1
            self.failure(exc, phase="CLEANUP" if self.db_ready else "STARTUP",
                         committed=None if self.db_ready else False)
            raise
        finally:
            try:
                self.close()
            except Exception as exc:
                self.exit_code = 1
                self.failure(exc, phase="CLEANUP")
                raise
            finally:
                self.info("APP_STOP frontend=GUI exit_code=%d", self.exit_code)
                close_logging(self.logger)

    def start(self, session):
        self.db_ready = True
        self.clock_hold = session.initial_clock_hold
        self.info("DB_READY schema=%s mode=%s sound=%s", getattr(session,"schema_version",1), session.input_source,
                  "ON" if self.audio.enabled else "OFF")
        if self.clock_hold:
            self.warning("CLOCK_HOLD_ACTIVE")
        if getattr(session, "schema_version", 1) in (11, 12):
            self.alerts.start(self.config.db, self.config.branch, session.input_source,
                              session.schema_version, self.clock_hold, self)
        if not self.backup_enabled:
            self.warning("BACKUP_DISABLED")
            return
        try:
            self.backup_worker = self.backup_factory(
                self.config.db, self.config.backups, self.config.interval,
                self.config.keep, self.logger, on_status=self._on_backup_status)
            self.backup_worker.start()
            self.info("BACKUP_STARTED interval_minutes=%d keep=%d",
                      self.config.interval, self.config.keep)
        except Exception as exc:
            self._on_backup_status("START_FAILED")
            self._try_log(lambda logger: logger.error("BACKUP_START_FAILED exception=%s",
                                                       type(exc).__name__))

    def _on_backup_status(self, state):
        # Called from background thread; latest state only, not a growing queue.
        with self._lock:
            self._backup_state = state

    def input_blocked(self):
        self.db_failed = True
        self.exit_code = 1

    def poll(self, window):
        with self._lock:
            backup, log_problem = self._backup_state, self._log_problem
        if self.logger is not None:
            log_problem = log_problem or any(
                getattr(h, "write_failed", False) is True for h in self.logger.handlers)
        if log_problem and not self._log_warned:
            window.append_log("시스템 파일 로그 기록 실패 · 디스크 공간 및 권한을 확인하세요.", level="warning")
            self._log_warned = True
        label, notice = BACKUP_LABELS.get(backup, ("확인 필요", None))
        if backup != self._last_backup:
            self._last_backup = backup
            if notice:
                window.append_log(notice[0], level=notice[1])
        status = (
            f"DB: {'확인 필요' if self.db_failed else '연결 정상'} | "
            f"시간: {'SUSPECT · 관리자 확인' if self.clock_hold else 'LOCAL · 로컬 편차 감시'} | "
            f"백업: {label} | 파일 로그: {'오류' if self._log_warned else 'ON'}"
        )
        if status != self._last_status:
            window.set_operating_status(status)
            self._last_status = status

    def close(self):
        # No background thread is allowed to access the window.
        # Existing STEP14 worker owns its own snapshot connection and lock.
        try:
            self.alerts.close()
            if self.backup_worker is not None:
                self.backup_worker.close()
        finally:
            self.audio.close()
            self.audio.join()
