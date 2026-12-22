"""Live GUI SQLite session and one in-flight request, owned by one worker thread."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing, nullcontext
from app.database.connection import get_connection
from app.infrastructure.cli_deployment import CrashJournal, DeploymentError
from app.services.attendance_service import AttendanceService
from scripts.windows_autostart import instance_lock, check_config
from scripts.recovery_status import inspect


class AttendanceSession:
    def __init__(self, config, journal):
        self.config, self.journal = config, journal
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="attendance-db")
        self.conn = self.service = self.pending = None
        self.initial_clock_hold = False
        try:
            self.executor.submit(self._open).result()
        except BaseException:
            self.close()
            raise

    def _open(self):
        conn = get_connection(self.config.db)
        try:
            row = conn.execute("""SELECT b.branch_id,d.device_id,d.is_active,b.timezone
                FROM branches b JOIN devices d ON d.branch_id=b.branch_id
                WHERE b.branch_code=? AND d.device_code=?""",
                (self.config.branch,self.config.device)).fetchone()
            if row is None or not row["is_active"] or row["timezone"] != "Asia/Seoul":
                raise DeploymentError("Invalid device")
            self.service = AttendanceService(conn, row["branch_id"], row["device_id"])
            self.initial_clock_hold = bool(self.service.clock_state.get_hold())
            self.conn = conn
        except BaseException:
            conn.close()
            raise

    @property
    def input_source(self):
        return "HID" if self.config.mode == "HID" else "MANUAL_TEST"

    def submit(self, scan, *, action):
        if action not in ("CHECK_IN", "CHECK_OUT"):
            raise ValueError("Explicit attendance action required")
        if scan.input_source != self.input_source:
            raise ValueError("Unexpected input source")
        if self.pending is not None:
            raise RuntimeError("Previous request not acknowledged")
        self.pending = self.executor.submit(self._process, scan, action)
        return self.pending

    def _process(self, scan, action):
        self.journal.write("IN_FLIGHT")
        return self.service.process(scan, action=action)

    def acknowledge(self, future):
        """Called after committed result is displayed, not on errors."""
        if future is not self.pending or not future.done() or future.exception() is not None:
            raise RuntimeError("Cannot acknowledge unresolved request")
        self.journal.write("IDLE")
        self.pending = None

    def _close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def close(self):
        try:
            self.executor.submit(self._close).result()
        finally:
            self.executor.shutdown(wait=True)


@contextmanager
def open_session(config, *, runtime_scope=None):
    """Use STEP15/16.2's shared locks and journal; no unsafe replay/acknowledgment."""
    # Initialize and close rotating file logs under the existing shared locks,
    # before DB validation, so competing launchers do not rotate the same files.
    with instance_lock(config.runtime_lock), instance_lock(config.db_lock):
        with runtime_scope() if runtime_scope is not None else nullcontext():
            with _open_locked_session(config) as session:
                yield session


@contextmanager
def _open_locked_session(config):
    check_config(config.db, config.branch, config.device)
    journal = CrashJournal(config.journal)
    prior = journal.read()
    if prior == "IN_FLIGHT":
        raise DeploymentError("RECOVERY_REQUIRED: inspect previous in-flight attendance")
    if prior in ("IDLE", "BOOTING"):
        with closing(get_connection(config.db, read_only=True)) as conn:
            code, report = inspect(conn, config.branch, config.device)
        if code != 0 or not report["integrity_ok"] or report["foreign_key_violations"]:
            raise DeploymentError("RECOVERY_REQUIRED: DB/clock inspection failed")
    journal.write("BOOTING")
    session = AttendanceSession(config, journal)
    try:
        journal.write("IDLE")
        yield session
    finally:
        session.close()
        # On unknown/undisplayed result keep IN_FLIGHT; never acknowledge
        # based only on a process or window closing.
        if session.pending is None:
            journal.write("CLEAN")
