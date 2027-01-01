"""Employee entry points with isolated v11 SQLite files, no reader or display."""
import json
import threading
from unittest.mock import Mock, patch

import attendance_cli
import attendance_gui_entry
import cli_entry
from app.employee_gui.operations import GuiOperations
from app.employee_gui.session import open_session
from app.infrastructure.attendance_alert_worker import AttendanceAlertWorker
from app.infrastructure.cli_deployment import load_config
from app.infrastructure.embedded_alert_worker import EmbeddedAlertWorker
from app.services.attendance_alert import inspect_branch
from scripts.windows_autostart import instance_lock, AlreadyRunning
from test_admin_attendance_review_gui import ReviewFixture, D, T


class EmbeddedTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.shift("s","a",D,"09:00","18:00",kind="CONTRACTED")
        self.path = self.folder/"cli_config.json"
        self.path.write_text(json.dumps(dict(db_path=self.db.name,branch_code="BR",device_code="DEV",
            mode="HID",log_dir="logs",backup_dir="backups",backup_interval_minutes=60,backup_keep=3,
            no_sound=True,plain=True,restart_limit=0,restart_delay_seconds=5)),encoding="utf-8")
        self.cfg = load_config(self.path)
        self.done = threading.Event()
        self.logger = Mock()
        self.host = EmbeddedAlertWorker()
        self.addCleanup(self.host.close)
        self.lock = AttendanceAlertWorker(self.db, "BR").lock
        self.args = ["--db",str(self.db),"--branch-code","BR","--device-code","DEV",
                     "--plain","--no-sound","--no-auto-backup","--log-dir",str(self.cfg.logs)]

    def scan(self, path, branch, now):
        self.scanner = threading.current_thread()
        result = inspect_branch(path,branch,T+600)
        self.done.set()
        return result

    def start(self):
        self.host.start(self.db, "BR", "HID", 11, False, self.logger)

    def assert_alert(self):
        self.assertEqual(self.query("SELECT event_type FROM attendance_alerts"),[("MISSING_CHECK_IN",)])
        self.assertEqual(self.query("SELECT * FROM attendance_events"),[])
        self.assertFalse(self.scanner.is_alive())
        with instance_lock(self.lock):
            pass

    @patch("app.infrastructure.attendance_alert_worker.inspect_branch")
    def test_idle_cli_scan_and_eof(self, inspect):
        inspect.side_effect = self.scan
        def reader(prompt):
            self.done.wait(5)
            raise EOFError
        with patch("builtins.input",reader),patch("builtins.print"):
            self.assertEqual(attendance_cli.main(self.args+["--hid"]),0)
        self.assert_alert()

    @patch("app.infrastructure.attendance_alert_worker.inspect_branch")
    def test_gui_live_session_without_backup(self, inspect):
        inspect.side_effect = self.scan
        ops = GuiOperations(self.cfg, sound=False, backup=False)
        with open_session(self.cfg,runtime_scope=ops.logging_scope,supervised=True) as session:
            ops.start(session)
            self.assertTrue(self.done.wait(5))
            with self.assertRaises(AlreadyRunning):
                AttendanceAlertWorker(self.db,"BR").run(once=True)
        self.assert_alert()

    @patch("app.infrastructure.attendance_alert_worker.inspect_branch")
    def test_standby_takeover_and_duplicate_suppression(self, inspect):
        inspect.side_effect = self.scan
        standby = threading.Event()
        self.logger.info.side_effect = lambda msg,*a: standby.set() if msg=="ALERT_WORKER_STANDBY" else None
        self.host.RETRY_SECONDS = 0.03
        with instance_lock(self.lock):
            self.start()
            self.assertTrue(standby.wait(5))
            inspect.assert_not_called()
        self.assertTrue(self.done.wait(5))
        self.host.close()
        self.assertEqual(inspect_branch(self.db,"BR",T+601)[1],[])
        self.assert_alert()

    def test_shutdown_in_standby(self):
        with instance_lock(self.lock):
            self.start()
            self.host.close()
            self.assertFalse(self.host.thread.is_alive())

    def test_old_schema_manual_and_clock_hold(self):
        for source,version,hold in [("MANUAL_TEST",11,False),("HID",10,False),("HID",11,True)]:
            self.host.start(self.db,"BR",source,version,hold,self.logger)
            self.assertIsNone(self.host.thread)
        self.assertFalse(self.lock.exists())

    def test_check_only(self):
        with patch.object(EmbeddedAlertWorker,"start") as launch:
            for entry in (attendance_gui_entry,cli_entry):
                self.assertEqual(entry.main(["--config",str(self.path),"--check"]),0)
            launch.assert_not_called()

    def test_manual_cli(self):
        with patch("builtins.input",side_effect=EOFError),patch("builtins.print"):
            self.assertEqual(attendance_cli.main(self.args),0)
        self.assertFalse(self.lock.exists())

    def test_thread_creation_error_isolated(self):
        with patch("app.infrastructure.embedded_alert_worker.Thread.start",side_effect=RuntimeError):
            self.start()
        self.assertIsNone(self.host.thread)
        self.logger.warning.assert_called_once()

    def test_worker_exception_isolated(self):
        with patch.object(AttendanceAlertWorker,"tick",side_effect=RuntimeError("private")):
            self.start()
            self.host.thread.join(5)
            self.assertFalse(self.host.thread.is_alive())
            self.assertNotIn("private",str(self.logger.mock_calls))
            self.logger.warning.assert_called_once()

    def test_transient_failure_interruptible(self):
        self.logger.warning.side_effect = lambda *args:self.done.set()
        with patch.object(AttendanceAlertWorker,"tick",side_effect=OSError):
            self.start()
            self.assertTrue(self.done.wait(5))
            self.host.stop()
            self.host.thread.join(2)
            self.assertFalse(self.host.thread.is_alive())

    @patch("app.infrastructure.attendance_alert_worker.inspect_branch")
    def test_employee_checks_in_while_scanner_is_live(self, inspect):
        tagged = threading.Event()
        resolved = threading.Event()
        def controlled_scan(path, branch, now):
            after = tagged.is_set()
            _, events = inspect_branch(path,branch,T+(1020 if after else 600))
            (resolved if after else self.done).set()
            return (60 if after else 0.1), events
        inspect.side_effect = controlled_scan
        self.start()
        self.assertTrue(self.done.wait(5))
        self.tag(T+1020,100,"CHECK_IN")
        tagged.set()
        self.assertTrue(resolved.wait(5))
        self.host.close()
        self.assertEqual(self.query("SELECT event_type,status FROM attendance_alerts ORDER BY event_type"),
                         [("LATE_CHECK_IN","ACTIVE"),("MISSING_CHECK_IN","RESOLVED")])
        self.assertEqual(self.query("SELECT count(*) FROM attendance_events"),[(1,)])
        self.assertEqual(self.query("SELECT status FROM attendance_records"),[("OPEN",)])

    def test_gui_clock_hold_stops_worker(self):
        ops = GuiOperations(self.cfg,sound=False,backup=False)
        from types import SimpleNamespace
        with ops.logging_scope():
            with patch.object(AttendanceAlertWorker, "tick",return_value=(60,[])):
                ops.start(SimpleNamespace(initial_clock_hold=False,schema_version=11,input_source="HID"))
                with patch("app.employee_gui.operations.log_result"):
                    ops.committed(SimpleNamespace(clock_quality="SUSPECT"),1)
                self.assertTrue(ops.alerts.worker.stop_event.is_set())
        self.assertFalse(ops.alerts.thread.is_alive())
