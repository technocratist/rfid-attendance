"""Real SQLite backup/restore, failure and CLI integration; only temp DBs."""
from contextlib import closing, redirect_stdout, redirect_stderr
from datetime import datetime, timezone
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import attendance_cli
from app.database.connection import get_connection
from app.infrastructure.backup_worker import BackupWorker
from app.services import backup_service as b
from scripts.db_backup import main as backup_main

ROOT = Path(__file__).resolve().parents[1]


# Isolated integration helper for the idle-input worker test. No mocks of
# create_snapshot: it must publish and validate a real snapshot.
IDLE_BACKUP_CHILD = """
from contextlib import closing
import logging
from pathlib import Path
import sys
import threading

import attendance_cli
from app.database.connection import get_connection
from app.infrastructure.backup_worker import BackupWorker
from app.services.backup_service import BACKUP_TIMEOUT

db = Path(sys.argv[1])
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("backup-test-idle")
finished = threading.Event()
states = []
reads = 0


def on_status(state):
    states.append(state)
    if state != "RUNNING":
        finished.set()


worker = BackupWorker(db, None, 60, 5, logger, on_status=on_status)


def reader(_):
    global reads
    reads += 1
    if not finished.wait(BACKUP_TIMEOUT + 5):
        raise TimeoutError("Backup did not finish while RFID input was idle")
    if states[-1] not in ("OK", "RETENTION_WARNING"):
        raise RuntimeError("Backup did not create a snapshot: " + states[-1])
    raise EOFError


try:
    with closing(get_connection(db)) as conn:
        code = attendance_cli.run(conn, "BR", "DEV", reader=reader, sound=False,
                                  emit=lambda _: None, logger=logger,
                                  backup_worker=worker)
finally:
    worker.close()

alive = worker.thread is not None and worker.thread.is_alive()
print("CLI exit:", code, "backup states:", states, "reader calls:", reads, "worker alive:", alive)
if code != 0 or reads != 1 or alive or not states or states[-1] not in ("OK", "RETENTION_WARNING"):
    raise SystemExit(1)
print("IDLE_BACKUP_OK")
"""


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rfid-backup-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "attendance.db"
        self.conn = get_connection_after_schema(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
        self.conn.execute("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Test')")
        self.conn.execute("INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('a','admin','SECRET_HASH','Test')")
        self.conn.execute("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','EMP','PRIVATE_NAME','2020-01-01')")
        self.conn.execute("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('c','b','0001234567','001')")
        self.conn.execute("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,'a')")

    def make(self, **kwargs):
        return b.create_snapshot(self.db, **kwargs)

    def restored(self, folder, name="recovered.db"):
        return b.restore_snapshot(folder, self.root / name)

    def query(self, path, sql):
        with closing(sqlite3.connect(path)) as conn:
            return conn.execute(sql).fetchall()

    def test_wal_uncheckpointed_committed_data(self):
        self.conn.execute("PRAGMA wal_autocheckpoint=0")
        self.conn.execute("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e2','b','EMP2','Second','2020-01-01')")
        self.assertGreater(Path(str(self.db)+"-wal").stat().st_size, 0)
        result = self.make()
        b.verify_snapshot(result.snapshot.folder)
        self.assertEqual(self.query(result.snapshot.db, "SELECT count(*) FROM employees"), [(2,)])
        self.assertFalse(Path(str(result.snapshot.db)+"-wal").exists())
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_uncommitted_rows_excluded(self):
        self.conn.execute("BEGIN IMMEDIATE")
        self.conn.execute("UPDATE employees SET name='UNCOMMITTED'")
        try:
            result = self.make()
            self.assertEqual(self.query(result.snapshot.db, "SELECT name FROM employees"), [("PRIVATE_NAME",)])
        finally:
            self.conn.rollback()

    def test_restore_produces_wal_and_preserves_source(self):
        s = self.make().snapshot
        self.conn.execute("UPDATE employees SET name='NEWER'")
        target = self.restored(s.folder)
        self.assertEqual(self.query(target, "PRAGMA journal_mode"), [("wal",)])
        self.assertEqual(self.query(target, "PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.query(target, "PRAGMA foreign_key_check"), [])
        self.assertEqual(self.query(target, "SELECT name FROM employees"), [("PRIVATE_NAME",)])
        self.assertEqual(self.conn.execute("SELECT name FROM employees").fetchone()[0], "NEWER")
        self.assertEqual(self.query(target, "SELECT password_hash FROM admin_users"), [("SECRET_HASH",)])
        b.verify_snapshot(s.folder)

    def test_no_overwrite_existing(self):
        s = self.make().snapshot
        before = self.db.read_bytes()
        with self.assertRaises(FileExistsError):
            b.restore_snapshot(s.folder, self.db)
        self.assertEqual(self.db.read_bytes(), before)

    def test_no_overwrite_race(self):
        s = self.make().snapshot
        target = self.root / "new.db"
        real_link = os.link
        def race(temp, dest):
            Path(dest).write_bytes(b"unrelated")
            return real_link(temp, dest)
        with patch.object(b.os, "link", side_effect=race), self.assertRaises(FileExistsError):
            b.restore_snapshot(s.folder, target)
        self.assertEqual(target.read_bytes(), b"unrelated")
        self.assertFalse(list(self.root.glob(".restore-*")))

    def test_restore_existing_sidecar_refused(self):
        s = self.make().snapshot
        target = self.root / "new.db"
        Path(str(target)+"-wal").touch()
        with self.assertRaises(b.BackupError):
            b.restore_snapshot(s.folder, target)
        self.assertFalse(target.exists())

    def test_restore_inside_bundle_refused(self):
        s = self.make().snapshot
        with self.assertRaises(b.BackupError):
            b.restore_snapshot(s.folder, s.folder / "new.db")
        b.verify_snapshot(s.folder)

    def test_corrupted_checksum_refused(self):
        s = self.make().snapshot
        with s.db.open("r+b") as f:
            f.seek(100)
            f.write(b"CORRUPTED")
        with self.assertRaises(b.BackupError):
            b.verify_snapshot(s.folder)
        with self.assertRaises(b.BackupError):
            self.restored(s.folder)
        self.assertFalse((self.root/"recovered.db").exists())

    def test_wrong_manifest_refused(self):
        s = self.make().snapshot
        m = s.folder / b.MANIFEST_NAME
        m.write_text('{"format": 99}', encoding="utf-8")
        with self.assertRaises(b.BackupError):
            b.verify_snapshot(s.folder)
        self.assertEqual(b.list_snapshots(self.db), ([], 1))

    def test_sidecar_refused(self):
        s = self.make().snapshot
        Path(str(s.db)+"-wal").touch()
        with self.assertRaises(b.BackupError):
            b.verify_snapshot(s.folder)

    def test_schema_version_refused(self):
        self.conn.execute("PRAGMA user_version=99")
        with self.assertRaises(b.BackupError):
            self.make()
        self.assertEqual(b.list_snapshots(self.db), ([], 0))

    def test_missing_schema_object_refused(self):
        self.conn.execute("DROP TRIGGER audit_no_update")
        with self.assertRaises(b.BackupError):
            self.make()

    def test_fk_violation_refused(self):
        self.conn.execute("PRAGMA foreign_keys=OFF")
        self.conn.execute("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('orphan','missing','O','Orphan','2020-01-01')")
        with self.assertRaises(b.BackupError):
            self.make()
        self.assertEqual(b.list_snapshots(self.db), ([], 0))

    def test_integrity_check_even_if_digest_recomputed(self):
        s = self.make().snapshot
        with closing(sqlite3.connect(s.db)) as conn:
            conn.execute("DROP TRIGGER audit_no_update")
        path = s.folder / b.MANIFEST_NAME
        manifest = json.loads(path.read_text())
        manifest["sha256"] = hashlib.sha256(s.db.read_bytes()).hexdigest()
        manifest["size_bytes"] = s.db.stat().st_size
        path.write_text(json.dumps(manifest))
        with self.assertRaises(b.BackupError):
            b.verify_snapshot(s.folder)

    def test_missing_db_does_not_create(self):
        missing = self.root / "missing.db"
        with self.assertRaises(FileNotFoundError):
            b.create_snapshot(missing)
        self.assertFalse(missing.exists())

    def test_retention_and_unknown_files(self):
        first = self.make(keep=2).snapshot
        root = b.backup_root(self.db)
        unrelated = root / "unrelated"
        unrelated.mkdir()
        (unrelated / "keep.txt").touch()
        incomplete = root / ".incomplete-test"
        incomplete.mkdir()
        self.make(keep=2)
        newest = self.make(keep=2)
        self.assertEqual(newest.removed, 1)
        self.assertFalse(first.folder.exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(incomplete.exists())
        self.assertEqual(len(b.list_snapshots(self.db)[0]), 2)

    def test_retention_preserves_corrupt_old_copy(self):
        first = self.make().snapshot
        with first.db.open("r+b") as f:
            f.seek(100)
            f.write(b"BAD")
        latest = self.make(keep=1)
        self.assertTrue(first.folder.exists())
        self.assertGreaterEqual(latest.retention_errors, 1)
        b.verify_snapshot(latest.snapshot.folder)

    def test_paths_isolated_even_same_filename(self):
        second_path = self.root / "second" / self.db.name
        second_path.parent.mkdir()
        with closing(get_connection_after_schema(second_path)):
            pass
        shared = self.root / "shared"
        a = self.make(backup_dir=shared, keep=1).snapshot
        c = b.create_snapshot(second_path, shared, keep=1).snapshot
        self.assertNotEqual(a.folder.parent, c.folder.parent)
        self.make(backup_dir=shared, keep=1)
        self.assertTrue(c.folder.exists())

    def test_recent_verified_snapshot_skips(self):
        snapshot = self.make().snapshot
        result = self.make(min_age_seconds=3600)
        self.assertFalse(result.created)
        self.assertEqual(result.snapshot, snapshot)

    def test_recent_invalid_snapshot_does_not_skip(self):
        s = self.make().snapshot
        with s.db.open("r+b") as f:
            f.seek(100)
            f.write(b"BAD")
        result = self.make(min_age_seconds=3600)
        self.assertTrue(result.created)
        self.assertNotEqual(s.folder, result.snapshot.folder)

    def test_cancelled_preserves_previous(self):
        s = self.make().snapshot
        with self.assertRaises(b.BackupCancelled):
            self.make(keep=1, cancel=lambda: True)
        b.verify_snapshot(s.folder)

    def test_insufficient_disk_space_preserves_old_backup(self):
        previous = self.make().snapshot
        with patch.object(b.shutil, "disk_usage", return_value=type("Usage", (), {"free": 0})()):
            with self.assertRaises(b.BackupError):
                self.make(keep=1)
        b.verify_snapshot(previous.folder)
        self.assertEqual(b.list_snapshots(self.db)[0], [previous])

    def test_partial_publish_never_visible(self):
        s = self.make().snapshot
        with patch.object(b, "_fsync_file", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.make(keep=1)
        self.assertEqual(b.list_snapshots(self.db)[0], [s])
        self.assertFalse(list(s.folder.parent.glob(".incomplete-*")))

    def test_process_killed_mid_backup_previous_survives(self):
        previous = self.make().snapshot
        marker = self.root / "barrier"
        source = (
            "import sys,time; from pathlib import Path; "
            "from app.services import backup_service as b; "
            "marker=Path(sys.argv[2]); "
            "b._fsync_file=lambda path: (marker.touch(),time.sleep(60)); "
            "b.create_snapshot(sys.argv[1],keep=1)"
        )
        proc = subprocess.Popen([sys.executable, "-c", source, str(self.db), str(marker)],
                                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic()+10
            while not marker.exists() and proc.poll() is None and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertTrue(marker.exists())
            self.assertEqual(b.list_snapshots(self.db)[0], [previous])
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=10)
        b.verify_snapshot(previous.folder)
        self.assertTrue(list(previous.folder.parent.glob(".incomplete-*")))
        self.assertTrue(self.make().created)

    def test_snapshot_consistency_under_concurrent_writer(self):
        self.conn.execute("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e2','b','EMP2','PRIVATE_NAME','2020-01-01')")
        ready = threading.Event()
        stop = threading.Event()
        errors = []
        def writer():
            try:
                with closing(get_connection(self.db)) as conn:
                    ready.set()
                    i = 0
                    while not stop.is_set():
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute("UPDATE employees SET name=? WHERE employee_id='e'", (str(i),))
                        time.sleep(.001)
                        conn.execute("UPDATE employees SET name=? WHERE employee_id='e2'", (str(i),))
                        conn.commit()
                        i += 1
                        time.sleep(.002)
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=writer)
        thread.start()
        try:
            self.assertTrue(ready.wait(5))
            for _ in range(5):
                s = self.make().snapshot
                self.assertEqual(self.query(s.db, "SELECT count(DISTINCT name) FROM employees"), [(1,)])
                b.verify_snapshot(s.folder)
        finally:
            stop.set()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)

    def test_restore_real_attendance_and_session(self):
        scans = iter(["0001234567"])
        def reader(_):
            try:
                return next(scans)
            except StopIteration:
                raise EOFError
        self.assertEqual(attendance_cli.run(self.conn,"BR","DEV",source="HID",reader=reader,
                                            sound=False,emit=lambda _:None),0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM attendance_records").fetchone()[0],1)
        s = self.make().snapshot
        recovered = self.restored(s.folder)
        for table in ("attendance_events","attendance_records","card_assignments","admin_users","app_settings","audit_logs","sync_outbox"):
            original = [tuple(r) for r in self.conn.execute("SELECT * FROM "+table)]
            self.assertEqual(self.query(recovered, "SELECT * FROM "+table), original)

    def test_process_lock(self):
        root = b.backup_root(self.db)
        with b._exclusive_lock(root):
            child = subprocess.run([sys.executable, "-m", "scripts.db_backup", "create",
                                    "--db", str(self.db)], cwd=ROOT,
                                   capture_output=True, text=True, timeout=12)
            self.assertEqual(child.returncode,1)
            self.assertIn("BackupBusy", child.stderr)
        self.assertTrue(self.make().created)

    def test_cli_manual_commands(self):
        output, error = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            self.assertEqual(backup_main(["create","--db",str(self.db)]),0)
            self.assertEqual(backup_main(["list","--db",str(self.db)]),0)
            s = b.list_snapshots(self.db)[0][0]
            self.assertEqual(backup_main(["verify","--snapshot",str(s.folder)]),0)
            self.assertEqual(backup_main(["restore","--snapshot",str(s.folder),
                                         "--target",str(self.root/"recovered.db"),"--confirm"]),0)
        for code in ("BACKUP_OK","VERIFY_OK","RESTORE_OK","completed=1"):
            self.assertIn(code, output.getvalue())
        self.assertNotIn("SECRET_HASH",output.getvalue()+error.getvalue())

    def test_cli_requires_restore_confirmation(self):
        s = self.make().snapshot
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            backup_main(["restore","--snapshot",str(s.folder), "--target",str(self.root/"new.db")])
        self.assertEqual(exc.exception.code, 2)
        self.assertFalse((self.root/"new.db").exists())

    def test_auto_worker_while_input_idle(self):
        # Keep real SQLite/CLI/BackupWorker integration. Run in a child
        # process so a stalled fsync or daemon worker cannot race the
        # parent TemporaryDirectory cleanup (Windows refuses open files).
        # Wait for the worker's terminal status, not a 10-second directory
        # polling loop. The production cancellation budget is 120 seconds.
        result = subprocess.run(
            [sys.executable, "-c", IDLE_BACKUP_CHILD, str(self.db)],
            cwd=ROOT, capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            timeout=b.BACKUP_TIMEOUT + 30,
        )
        diagnostic = (result.stdout + b"\n" + result.stderr).decode("utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, diagnostic)
        self.assertIn(b"IDLE_BACKUP_OK", result.stdout, diagnostic)
        snapshots, suspicious = b.list_snapshots(self.db)
        self.assertEqual(suspicious, 0)
        self.assertEqual(len(snapshots), 1, diagnostic)
        b.verify_snapshot(snapshots[0].folder)
        self.assertEqual(self.query(snapshots[0].db, "SELECT count(*) FROM attendance_events"), [(0,)])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM attendance_events").fetchone()[0], 0)

    def test_auto_failure_nonfatal_and_no_secrets(self):
        logger = logging.getLogger("backup-test")
        worker = BackupWorker(self.db, None, 60, 5, logger)
        self.addCleanup(worker.close)
        attempted = threading.Event()
        def fail(*args, **kwargs):
            attempted.set()
            raise OSError("SECRET_HASH PRIVATE_NAME")
        reads = iter(["0001234567"])
        def reader(_):
            if not attempted.wait(5):
                self.fail("Backup worker did not start")
            try:
                return next(reads)
            except StopIteration:
                raise EOFError
        with patch("app.infrastructure.backup_worker.create_snapshot", side_effect=fail), self.assertLogs(logger,level="ERROR") as logs:
            code = attendance_cli.run(self.conn,"BR","DEV",source="HID",reader=reader,
                                      sound=False,emit=lambda _:None,logger=logger,backup_worker=worker)
            worker.close()
        self.assertEqual(code,0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM attendance_events").fetchone()[0],1)
        self.assertIn("BACKUP_FAILED",str(logs.output))
        self.assertNotIn("SECRET_HASH",str(logs.output))

    def test_cli_opt_out(self):
        args=["--db",str(self.db),"--branch-code","BR","--device-code","DEV","--no-sound",
              "--log-dir",str(self.root/"logs"),"--no-auto-backup"]
        with patch("builtins.input", side_effect=EOFError), patch("attendance_cli.BackupWorker") as worker, redirect_stdout(io.StringIO()):
            # run's default reader is captured at import; replace run explicitly.
            with patch("attendance_cli.run", return_value=0) as run:
                self.assertEqual(attendance_cli.main(args),0)
                self.assertIsNone(run.call_args.kwargs["backup_worker"])
        worker.assert_not_called()

    def test_worker_periodic_attempt_with_fake_wait(self):
        logger = logging.getLogger("backup-test")
        worker = BackupWorker(self.db, None, 1, 2, logger)
        calls=[]
        result=self.make()
        def fake_wait(seconds):
            calls.append(seconds)
            if len(calls)==2:
                worker.stop_event.set()
            return worker.stop_event.is_set()
        with patch("app.infrastructure.backup_worker.create_snapshot",return_value=result) as create, patch.object(worker.stop_event,"wait",side_effect=fake_wait):
            worker._loop()
        self.assertEqual(create.call_count,2)
        self.assertEqual(calls,[60,60])


def get_connection_after_schema(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
    return get_connection(path)


if __name__ == "__main__":
    unittest.main()
