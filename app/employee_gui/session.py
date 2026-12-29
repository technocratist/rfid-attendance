"""Live GUI SQLite session and one in-flight request, owned by one worker thread."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema, schema_version
from app.infrastructure.cli_deployment import DeploymentError
from app.infrastructure.attendance_recovery import verify_start
from app.services.attendance_service import AttendanceService
from scripts.windows_autostart import instance_lock, check_config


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
            if not supports_attendance_schema(conn):
                raise DeploymentError("Unsupported schema version")
            self.schema_version = schema_version(conn)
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
        if self.pending is not None or self.journal.read() == "IN_FLIGHT":
            raise RuntimeError("Previous request not acknowledged")
        # Durable intent marker BEFORE the worker may start a transaction.
        self.journal.write("IN_FLIGHT")
        self.pending = self.executor.submit(self._process, scan, action)
        return self.pending

    def _process(self, scan, action):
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
def open_session(config, *, runtime_scope=None, supervised=False, acknowledge=False):
    """Use STEP15/16.2's shared locks and journal; no unsafe replay/acknowledgment."""
    # Initialize and close rotating file logs under the existing shared locks,
    # before DB validation, so competing launchers do not rotate the same files.
    # Supervisor owns runtime lock for its entire lifetime; child owns DB lock.
    guard = nullcontext() if supervised else instance_lock(config.runtime_lock)
    with guard, instance_lock(config.db_lock):
        with runtime_scope() if runtime_scope is not None else nullcontext():
            with _open_locked_session(config, acknowledge=acknowledge) as session:
                yield session


@contextmanager
def _open_locked_session(config, *, acknowledge=False):
    check_config(config.db, config.branch, config.device)
    journal = verify_start(config.db, config.branch, config.device, acknowledge=acknowledge)
    journal.write("BOOTING")
    session = AttendanceSession(config, journal)
    try:
        journal.write("IDLE")
        yield session
    finally:
        session.close()
        # On unknown/undisplayed result keep IN_FLIGHT; never acknowledge
        # based only on a process or window closing.
        if session.pending is None and journal.read() != "IN_FLIGHT":
            journal.write("CLEAN")
