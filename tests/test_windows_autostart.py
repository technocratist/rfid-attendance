from contextlib import closing, redirect_stdout, redirect_stderr
import io
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from scripts.windows_autostart import main, instance_lock, check_config, AlreadyRunning


class AutostartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "attendance test.db"
        self.runtime = self.root / "runtime"
        schema = Path(__file__).resolve().parents[1] / "app/database/schema_v1.sql"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.executescript("""
                INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR 1','Test');
                INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV 1','Test');
            """)
        self.args = ["--db", str(self.db), "--branch-code", "BR 1",
                     "--device-code", "DEV 1", "--mode", "TEST"]
        self.cli = Mock(return_value=0)

    def launch(self, args=None, *, tty=True):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = main(self.args if args is None else args, cli_main=self.cli,
                        console_check=lambda: tty, runtime_dir=self.runtime)
        return code, out.getvalue() + err.getvalue()

    def update(self, sql):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(sql)

    def test_preflight_read_only_no_locks_or_cli(self):
        self.assertEqual(self.launch(self.args + ["--check"], tty=False)[0], 0)
        self.assertFalse(self.runtime.exists())
        self.cli.assert_not_called()
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM attendance_events").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0], 0)

    def test_windows_path_with_spaces_and_test_mode(self):
        self.assertEqual(self.launch()[0], 0)
        args = self.cli.call_args.args[0]
        self.assertIn(f"--db={self.db.resolve()}", args)
        self.assertIn("--branch-code=BR 1", args)
        self.assertIn("--device-code=DEV 1", args)
        self.assertNotIn("--hid", args)

    def test_hid_and_no_sound(self):
        self.assertEqual(self.launch(self.args[:-1] + ["HID", "--no-sound"])[0], 0)
        args = self.cli.call_args.args[0]
        self.assertIn("--hid", args)
        self.assertIn("--no-sound", args)

    def test_step14_backup_configuration_forwarded(self):
        backup_dir = self.root / "separate backup directory"
        args = self.args + ["--backup-dir", str(backup_dir), "--backup-interval-minutes", "30", "--backup-keep", "80"]
        self.assertEqual(self.launch(args + ["--check"], tty=False)[0], 0)
        self.assertFalse(backup_dir.exists())
        self.cli.assert_not_called()
        self.assertEqual(self.launch(args)[0], 0)
        kwargs = self.cli.call_args.args[0]
        self.assertIn(f"--backup-dir={backup_dir.resolve()}", kwargs)
        self.assertIn("--backup-interval-minutes=30", kwargs)
        self.assertIn("--backup-keep=80", kwargs)

    def test_mode_required(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            main(self.args[:-2], cli_main=self.cli)
        self.assertEqual(cm.exception.code, 2)
        self.cli.assert_not_called()

    def test_missing_db_does_not_create_file(self):
        nonexistent = self.root / "missing.db"
        self.assertEqual(self.launch(["--db", str(nonexistent)] + self.args[2:])[0], 2)
        self.assertFalse(nonexistent.exists())
        self.cli.assert_not_called()

    def test_wrong_device(self):
        self.assertEqual(self.launch(self.args[:5]+["OTHER"]+self.args[6:])[0], 2)
        self.cli.assert_not_called()

    def test_inactive_device(self):
        self.update("UPDATE devices SET is_active=0")
        self.assertEqual(self.launch()[0], 2)
        self.cli.assert_not_called()

    def test_wrong_timezone(self):
        self.update("UPDATE branches SET timezone='UTC'")
        self.assertEqual(self.launch()[0], 2)
        self.cli.assert_not_called()

    def test_schema_version(self):
        self.update("PRAGMA user_version=2")
        self.assertEqual(self.launch()[0], 2)
        self.cli.assert_not_called()

    def test_invalid_setting(self):
        self.update("UPDATE app_settings SET value_json='0' WHERE setting_key='duplicate_window_seconds'")
        self.assertEqual(self.launch()[0], 2)
        self.cli.assert_not_called()

    def test_console_required(self):
        code, msg = self.launch(tty=False)
        self.assertEqual(code, 3)
        self.assertIn("STARTUP_CONSOLE_REQUIRED", msg)
        self.cli.assert_not_called()

    def test_project_lock_blocks_second_launcher(self):
        with instance_lock(self.runtime / "attendance.lock"):
            self.assertEqual(self.launch()[0], 4)
            self.cli.assert_not_called()
        self.assertEqual(self.launch()[0], 0)

    def test_db_lock_blocks_other_project(self):
        with instance_lock(self.db.with_name(self.db.name + ".rfid-launcher.lock")):
            self.assertEqual(self.launch()[0], 4)
            self.cli.assert_not_called()
        self.assertEqual(self.launch()[0], 0)

    def test_lock_released_even_on_cli_failure_no_retry(self):
        self.cli.return_value = 1
        self.assertEqual(self.launch()[0], 1)
        self.cli.assert_called_once()
        self.cli.return_value = 0
        self.assertEqual(self.launch()[0], 0)
        self.assertEqual(self.cli.call_count, 2)

    def test_process_held_lock_and_release_on_process_exit(self):
        lock = self.runtime / "process.lock"
        source = ("import sys; from scripts.windows_autostart import instance_lock; "
                  "ctx=instance_lock(sys.argv[1]); ctx.__enter__(); print('LOCKED',flush=True); "
                  "sys.stdin.read()")
        proc = subprocess.Popen([sys.executable, "-c", source, str(lock)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(), "LOCKED")
            with self.assertRaises(AlreadyRunning):
                with instance_lock(lock):
                    self.fail("Second process obtained lock")
        finally:
            proc.kill()
            proc.communicate(timeout=10)
        with instance_lock(lock):
            self.assertTrue(lock.exists())

    def test_unwritable_runtime_path(self):
        self.runtime.touch()
        self.assertEqual(self.launch()[0], 5)
        self.cli.assert_not_called()

    def test_check_uses_parameterized_lookup(self):
        self.assertRaises(RuntimeError, check_config, self.db, "' OR 1=1 --", "DEV 1")


if __name__ == "__main__":
    unittest.main()
