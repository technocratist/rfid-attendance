"""Process-level crash/restart tests. Destructive actions are confined to temp DBs."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import os
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from app.database.connection import get_connection
from scripts.release_clock_hold import release
from scripts.recovery_status import inspect
from app.services.backup_service import create_snapshot, verify_snapshot, restore_snapshot

ROOT = Path(__file__).resolve().parents[1]
# 23:50 KST; overnight tests cross a local date boundary.
T = int(datetime(2026, 12, 19, 14, 50, tzinfo=timezone.utc).timestamp())
UID = "0001234567"

# Runs in a separate Python process. Patches only the test process's input clock
# and adds barriers around the existing real AttendanceService transaction.
# The parent kills the worker only after the expected boundary is reached.
WORKER = r"""
import sys
from pathlib import Path
import time
import attendance_cli as cli
from app.infrastructure import rfid_reader
from app.infrastructure.system_clock import ClockMonitor
from app.services.attendance_service import AttendanceService
stamp = int(sys.argv[1])
stage = sys.argv[2]
marker = Path(sys.argv[3])
launcher = sys.argv[4] == 'yes'
sandbox = marker.parent
rfid_reader.capture_clock = lambda: (stamp, 100.0)
def barrier(at):
    if stage == at:
        marker.write_text(at, encoding='ascii')
        time.sleep(30)
        raise RuntimeError('Test barrier timed out')
class TestService(AttendanceService):
    def __init__(self, *a, **kw):
        kw['clock_monitor'] = ClockMonitor(stamp, 100.0)
        super().__init__(*a, **kw)
    def _process(self, scan):
        result = super()._process(scan)
        barrier('before_commit')
        return result
    def process(self, scan):
        result = super().process(scan)
        barrier('after_commit')
        return result
cli.AttendanceService = TestService
if launcher:
    from scripts import windows_autostart as launch
    launch.ROOT = sandbox
    raise SystemExit(launch.main(sys.argv[5:], console_check=lambda: True))
raise SystemExit(cli.main(sys.argv[5:]))
"""


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rfid-step16-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "attendance test.db"
        self.logs = self.root / "logs"
        self.marker = self.root / "test-barrier"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT / "app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.executescript("""
                INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test');
                INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Test');
                INSERT INTO admin_users(admin_id,username,password_hash,display_name)
                    VALUES('a','test-admin','TEST-SECRET-HASH','Test');
                INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on)
                    VALUES('e','b','EMP','TEST-PRIVATE-NAME','2020-01-01');
                INSERT INTO rfid_cards(card_id,branch_id,uid,card_number)
                    VALUES('c','b','0001234567','CARD');
                INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by)
                    VALUES('as','b','c','e',100,'a');
            """)
        self.env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

    def args(self, *, db=None, mode="HID", launcher=False):
        args = ["--db", str(self.db if db is None else db),
                "--branch-code", "BR", "--device-code", "DEV", "--no-sound"]
        if launcher:
            return args + ["--mode", mode]
        return args + ["--log-dir", str(self.logs)] + (["--hid"] if mode == "HID" else [])

    def command(self, stamp, *, stage="none", db=None, mode="HID", launcher=False):
        return [sys.executable, "-u", "-c", WORKER, str(stamp), stage,
                str(self.marker), "yes" if launcher else "no",
                *self.args(db=db, mode=mode, launcher=launcher)]

    def cli(self, stamp, *, code=0, scans=UID+"\n", db=None, mode="HID", launcher=False):
        result = subprocess.run(self.command(stamp, db=db, mode=mode, launcher=launcher),
                                cwd=ROOT, env=self.env, input=scans, text=True,
                                encoding="utf-8", capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def start_barrier(self, stage, stamp, *, launcher=False):
        self.marker.unlink(missing_ok=True)
        proc = subprocess.Popen(self.command(stamp, stage=stage, launcher=launcher),
                                cwd=ROOT, env=self.env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # Register cleanup immediately, including assertion/timeout paths.
        self.addCleanup(self.close_process, proc)
        proc.stdin.write((UID+"\n").encode("ascii"))
        proc.stdin.flush()
        deadline = time.monotonic()+10
        while not self.marker.exists():
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                self.fail(f"Worker exited before {stage}: {stdout!r} {stderr!r}")
            if time.monotonic() > deadline:
                self.fail(f"Worker never reached {stage}")
            time.sleep(.02)
        self.assertIsNone(proc.poll())
        return proc

    @staticmethod
    def close_process(proc):
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=10)

    def kill_at(self, stage, stamp, *, launcher=False):
        proc = self.start_barrier(stage, stamp, launcher=launcher)
        self.close_process(proc)
        self.assertNotEqual(proc.returncode, 0)

    def query(self, sql, args=()):
        # These are isolated test databases, including databases left by a
        # forcibly killed process. Permit SQLite's native WAL recovery using
        # mode=rw; keep SQL data/schema writes prohibited via query_only.
        # A true mode=ro connection can fail during post-crash WAL recovery
        # on Windows (e.g. SQLITE_IOERR_TRUNCATE). Never delete WAL/SHM files.
        try:
            with closing(get_connection(self.db, read_only=False)) as conn:
                conn.execute("PRAGMA query_only = ON")
                return [tuple(row) for row in conn.execute(sql, args)]
        except sqlite3.Error as exc:
            # Preserve the original failure (no retries or ignored assertions),
            # with extended result code/name for Windows troubleshooting.
            exc.add_note(
                f"SQLite error code: {getattr(exc, 'sqlite_errorcode', None)}; "
                f"SQLite error name: {getattr(exc, 'sqlite_errorname', None)}"
            )
            raise

    def write(self, sql):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql)

    def outcomes(self):
        return [r[0] for r in self.query("SELECT outcome FROM attendance_events ORDER BY rowid")]

    def records(self):
        return self.query("SELECT record_id,status,work_date,check_in_at,check_out_at,revision FROM attendance_records ORDER BY rowid")

    def log(self, name="attendance.log"):
        path = self.logs / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def assert_integrity(self):
        self.assertEqual(self.query("PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])

    def test_recovery_query_guard_disallows_data_and_schema_writes(self):
        # The recovery-capable connection is logically read-only; it cannot
        # create a test attendance event or change the existing test records.
        self.cli(T)
        original = self.records()
        self.assertEqual(self.query("PRAGMA query_only"), [(1,)])
        with self.assertRaises(sqlite3.OperationalError) as error:
            self.query("UPDATE employees SET name='SHOULD-NOT-CHANGE' WHERE employee_id='e'")
        self.assertEqual(error.exception.sqlite_errorcode & 0xFF, sqlite3.SQLITE_READONLY)
        with self.assertRaises(sqlite3.OperationalError):
            self.query("CREATE TABLE should_not_exist(id INTEGER)")
        self.assertEqual(self.query("SELECT name FROM employees WHERE employee_id='e'"),
                         [("TEST-PRIVATE-NAME",)])
        self.assertEqual(self.outcomes(), ["CHECK_IN"])
        self.assertEqual(self.records(), original)
        self.assert_integrity()

    def test_normal_restart_uses_same_open_record(self):
        self.cli(T)
        rid = self.records()[0][0]
        self.cli(T+60)
        self.assertEqual(self.records(), [(rid,"COMPLETED","2026-12-19",T,T+60,2)])
        self.assertEqual(self.outcomes(), ["CHECK_IN","CHECK_OUT"])
        self.assertEqual(self.log().count("APP_START"), 2)
        self.assertEqual(self.log().count("APP_STOP exit_code=0"), 2)
        self.assert_integrity()

    def test_duplicate_sliding_window_survives_restarts(self):
        for offset in [0,1,3,6]:
            self.cli(T+offset)
        self.assertEqual(self.outcomes(), ["CHECK_IN","DUPLICATE","DUPLICATE","CHECK_OUT"])
        self.assertEqual(len(self.records()),1)
        self.assertEqual(self.records()[0][1],"COMPLETED")

    def test_restart_across_midnight(self):
        self.cli(T)
        self.cli(T+1200)
        self.assertEqual(self.records()[0][1:5], ("COMPLETED","2026-12-19",T,T+1200))
        self.assert_integrity()

    def test_long_open_session_not_automatically_closed(self):
        self.cli(T)
        self.cli(T+57601)
        self.assertEqual(self.outcomes(), ["CHECK_IN","REVIEW"])
        self.assertEqual(self.records()[0][1],"OPEN")
        self.assertIsNone(self.records()[0][4])

    def test_killed_after_mutation_before_checkin_commit(self):
        self.kill_at("before_commit",T)
        self.assertEqual(self.outcomes(),[])
        self.assertEqual(self.records(),[])
        self.assert_integrity()
        self.cli(T+1)
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.assertEqual(len(self.records()),1)

    def test_killed_before_checkout_commit_preserves_open(self):
        self.cli(T)
        original = self.records()[0]
        self.kill_at("before_commit",T+60)
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.assertEqual(self.records(),[original])
        self.assert_integrity()
        self.cli(T+61)
        self.assertEqual(self.records()[0][1],"COMPLETED")
        self.assertEqual(self.outcomes(),["CHECK_IN","CHECK_OUT"])

    def test_killed_after_commit_before_log_preserves_checkin(self):
        self.kill_at("after_commit",T)
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.assertEqual(self.records()[0][1],"OPEN")
        self.assertNotIn("TAG_COMMITTED",self.log())
        self.assert_integrity()
        # An empty restarted session does not replay anything.
        self.cli(T+1,scans="")
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.cli(T+2)
        self.assertEqual(self.outcomes(),["CHECK_IN","DUPLICATE"])
        self.assertEqual(self.records()[0][1],"OPEN")

    def test_killed_after_checkout_commit_preserves_completion(self):
        self.cli(T)
        self.kill_at("after_commit",T+60)
        rid,status,_,_,end,rev = self.records()[0]
        self.assertEqual((status,end,rev),("COMPLETED",T+60,2))
        self.cli(T+61)
        self.assertEqual(self.outcomes(),["CHECK_IN","CHECK_OUT","DUPLICATE"])
        self.assertEqual(self.records()[0][0],rid)
        self.assertEqual(len(self.records()),1)
        self.assert_integrity()

    def test_late_retag_is_not_idempotent_known_limit(self):
        # Documents the existing policy, NOT a desired recovery action.
        self.kill_at("after_commit",T)
        self.cli(T+10)
        self.assertEqual(self.outcomes(),["CHECK_IN","CHECK_OUT"])
        self.assertEqual(self.records()[0][1],"COMPLETED")

    def test_transaction_failure_rolls_back_then_restart(self):
        self.write("CREATE TRIGGER step16_fail BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'test'); END")
        self.cli(T,code=1)
        self.assertIn("DB_CONSTRAINT",self.log("error.log"))
        self.assertIn("commit=UNKNOWN",self.log("error.log"))
        self.assertEqual(self.outcomes(),[])
        self.assertEqual(self.records(),[])
        self.write("DROP TRIGGER step16_fail")
        self.cli(T+1)
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.assert_integrity()

    def test_db_busy_recovery(self):
        with closing(get_connection(self.db)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                self.cli(T,code=1)
                self.assertIn("DB_BUSY",self.log("error.log"))
            finally:
                blocker.rollback()
        self.assertEqual(self.outcomes(),[])
        self.cli(T+1)
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.assert_integrity()

    def test_missing_db_refused_without_creation(self):
        absent = self.root/"absent.db"
        self.cli(T,code=1,db=absent)
        self.assertFalse(absent.exists())
        self.assertIn("DB_NOT_FOUND",self.log("error.log"))

    def test_invalid_db_refused_without_rewrite(self):
        broken = self.root/"invalid.db"
        data = b"Not an SQLite file!"*20
        broken.write_bytes(data)
        self.cli(T,code=1,db=broken)
        self.assertEqual(broken.read_bytes(),data)
        self.assertIn("DB_CORRUPT",self.log("error.log"))

    def test_log_startup_failure_blocks_writes(self):
        self.logs.touch()
        result = self.cli(T,code=1)
        self.assertIn("LOG_INIT_ERROR",result.stderr)
        self.assertEqual(self.outcomes(),[])

    def test_clock_hold_persists_then_audited_release(self):
        self.cli(T)
        self.cli(T-20)
        self.cli(T+60)
        self.assertEqual(self.outcomes(),["CHECK_IN","REVIEW","REVIEW"])
        self.assertEqual(self.records()[0][1],"OPEN")
        self.assertEqual(self.query("SELECT count(*) FROM app_settings WHERE setting_key='clock_hold:d'"),[(1,)])
        with closing(get_connection(self.db)) as conn:
            release(conn,"BR","DEV","Test confirmed clock and inspected records",now=T+60)
        self.assertEqual(self.query("SELECT actor_type,action FROM audit_logs"),[("SYSTEM","CLOCK_HOLD_RELEASE")])
        self.cli(T+80)
        self.assertEqual(self.outcomes(),["CHECK_IN","REVIEW","REVIEW","CHECK_OUT"])
        self.assertEqual(self.records()[0][1],"COMPLETED")
        self.assert_integrity()

    def test_launcher_rejects_second_and_recovers_after_kill(self):
        proc = self.start_barrier("before_commit",T,launcher=True)
        try:
            result = self.cli(T+1,code=4,launcher=True)
            self.assertIn("STARTUP_ALREADY_RUNNING",result.stderr)
        finally:
            self.close_process(proc)
        self.assertEqual(self.outcomes(),[])
        blocked = self.cli(T+2,code=20,launcher=True)
        self.assertIn("RECOVERY_REQUIRED",blocked.stderr)
        self.assertEqual(self.outcomes(),[])
        # Explicit operator acknowledgement (no automatic re-tag).
        from cli_entry import worker
        from app.infrastructure.cli_deployment import load_config
        from unittest.mock import Mock
        config_path = self.root / "cli_config.json"
        config_path.write_text(json.dumps({"db_path":str(self.db),"branch_code":"BR",
            "device_code":"DEV","mode":"HID","log_dir":str(self.logs)}),encoding="utf-8")
        self.assertEqual(worker(load_config(config_path),acknowledge=True,cli_main=Mock(return_value=0)),0)
        self.assertEqual(self.outcomes(),[])
        self.cli(T+2,launcher=True)
        self.assertEqual(self.outcomes(),["CHECK_IN"])
        self.assert_integrity()

    def test_manual_test_after_restart_does_not_toggle(self):
        self.cli(T)
        self.cli(T+60,mode="TEST")
        self.assertEqual(self.outcomes(),["CHECK_IN","REVIEW"])
        self.assertEqual(self.records()[0][1],"OPEN")

    def test_read_only_diagnostic_and_privacy(self):
        self.cli(T)
        with closing(get_connection(self.db,read_only=True)) as conn:
            code, report = inspect(conn,"BR","DEV")
            self.assertFalse(conn.in_transaction)
        self.assertEqual(code,0)
        self.assertTrue(report["integrity_ok"])
        self.assertEqual(report["foreign_key_violations"],0)
        self.assertEqual(report["branch_unclosed_sessions"],1)
        self.assertFalse(report["restart_authorized"])
        self.assertEqual(report["device_recent_events"][0]["outcome"],"CHECK_IN")
        self.assertNotIn(UID,str(report))
        self.assertNotIn("TEST-PRIVATE-NAME",str(report))
        self.assertNotIn("TEST-SECRET-HASH",str(report))
        self.assertEqual(self.outcomes(),["CHECK_IN"])

    def test_diagnostic_refuses_write_connection(self):
        with closing(get_connection(self.db)) as conn:
            with self.assertRaises(RuntimeError):
                inspect(conn,"BR","DEV")

    def test_diagnostic_reports_clock_hold(self):
        self.cli(T)
        self.cli(T-10)
        with closing(get_connection(self.db,read_only=True)) as conn:
            code, report = inspect(conn,"BR","DEV")
        self.assertEqual(code,3)
        self.assertTrue(report["clock_hold"])

    def test_diagnostic_detects_foreign_key_violation(self):
        # Intentionally introduce inconsistency ONLY into the temporary test DB.
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('bad','missing','BAD','Test')")
        with closing(get_connection(self.db,read_only=True)) as conn:
            code, report = inspect(conn,"BR","DEV")
        self.assertEqual(code,1)
        self.assertEqual(report["foreign_key_violations"],1)

    def test_diagnostic_cli_refuses_missing_database(self):
        missing = self.root/"absent.db"
        result = subprocess.run([sys.executable,"-m","scripts.recovery_status","--db",str(missing),
                                 "--branch-code","BR","--device-code","DEV"],cwd=ROOT,env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode,2)
        self.assertFalse(missing.exists())


    def test_reference_backup_snapshot_restores_only_saved_state(self):
        # Reference SQLite backup API test, NOT a STEP 14 implementation test.
        self.cli(T)
        snapshot = self.root/"reference_snapshot.db"
        with closing(get_connection(self.db,read_only=True)) as source, closing(sqlite3.connect(snapshot)) as dest:
            source.backup(dest)
        self.cli(T+60)
        # A separate recovered copy has only the committed state at backup time.
        with closing(get_connection(snapshot,read_only=True)) as restored:
            self.assertEqual(restored.execute("SELECT status FROM attendance_records").fetchone()[0],"OPEN")
            self.assertEqual(restored.execute("SELECT count(*) FROM attendance_events").fetchone()[0],1)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(restored.execute("PRAGMA foreign_key_check").fetchall(),[])
        # Resume only the isolated copy; original database remains untouched.
        self.cli(T+120,db=snapshot)
        with closing(get_connection(snapshot,read_only=True)) as restored:
            self.assertEqual(restored.execute("SELECT status,check_out_at FROM attendance_records").fetchone()[:],
                             ("COMPLETED",T+120))
        self.assertEqual(self.records()[0][4],T+60)
        self.assert_integrity()

    def test_step14_verified_restore_and_launcher_restart_after_precommit_crash(self):
        # Only isolated test DBs. A validated snapshot of the persisted OPEN
        # session is restored to a different file after an interrupted checkout.
        self.cli(T, launcher=True)
        rid = self.records()[0][0]
        snapshot = create_snapshot(self.db).snapshot
        self.kill_at("before_commit", T+60, launcher=True)
        self.assertEqual(self.outcomes(), ["CHECK_IN"])
        self.assertEqual(self.records()[0][1], "OPEN")
        self.assert_integrity()
        self.assertEqual(verify_snapshot(snapshot.folder), snapshot)
        recovered = restore_snapshot(snapshot.folder, self.root/"recovered.db")
        with closing(get_connection(recovered, read_only=True)) as conn:
            code, report = inspect(conn, "BR", "DEV")
            self.assertEqual(code, 0)
            self.assertEqual(report["branch_unclosed_sessions"], 1)
            self.assertFalse(report["restart_authorized"])
            self.assertEqual(report["branch_recent_records"][0]["record_id"], rid)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        # Authorized simulated checkout after the inspection; no automatic replay.
        self.cli(T+120, db=recovered, launcher=True)
        with closing(get_connection(recovered, read_only=True)) as conn:
            row = conn.execute("SELECT record_id,status,check_out_at FROM attendance_records").fetchone()
            self.assertEqual(tuple(row), (rid, "COMPLETED", T+120))
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.records()[0][1], "OPEN")
        self.assertEqual(self.outcomes(), ["CHECK_IN"])
        verify_snapshot(snapshot.folder)

    def test_step14_restore_before_postcommit_crash_does_not_replay_or_replace(self):
        self.cli(T)
        snapshot = create_snapshot(self.db).snapshot
        # Checkout is actually committed, but the process is killed before log.
        self.kill_at("after_commit", T+60)
        self.assertEqual(self.outcomes(), ["CHECK_IN", "CHECK_OUT"])
        original = self.records()
        self.assertEqual(original[0][1], "COMPLETED")
        # Restoring a prior snapshot cannot reconstruct the missing checkout.
        recovered = restore_snapshot(snapshot.folder, self.root/"recovered.db")
        with closing(get_connection(recovered, read_only=True)) as conn:
            code, report = inspect(conn, "BR", "DEV")
            self.assertEqual(code, 0)
            self.assertFalse(report["restart_authorized"])
            self.assertEqual(report["branch_unclosed_sessions"], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM attendance_events").fetchone()[0], 1)
        # A restart without input MUST NOT automatically replay tags.
        self.cli(T+90, db=recovered, scans="", launcher=True)
        with closing(get_connection(recovered, read_only=True)) as conn:
            self.assertEqual(conn.execute("SELECT status FROM attendance_records").fetchone()[0], "OPEN")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM attendance_events").fetchone()[0], 1)
        with self.assertRaises(FileExistsError):
            restore_snapshot(snapshot.folder, self.db)
        self.assertEqual(self.records(), original)
        self.assert_integrity()

    def test_diagnostic_cli_healthy_database(self):
        self.cli(T)
        result = subprocess.run([sys.executable,"-m","scripts.recovery_status","--db",str(self.db),
                                 "--branch-code","BR","--device-code","DEV","--limit","1"],
                                cwd=ROOT,env=self.env,capture_output=True,text=True,encoding="utf-8",timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        report=json.loads(result.stdout)
        self.assertEqual(len(report["device_recent_events"]),1)
        self.assertFalse(report["restart_authorized"])
        self.assertEqual(self.outcomes(),["CHECK_IN"])


if __name__ == "__main__":
    unittest.main()
