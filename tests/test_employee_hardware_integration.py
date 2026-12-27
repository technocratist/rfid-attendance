"""STEP16.3.7: automated evidence checks with simulated Win32 HID key events.

Real DB, service, worker, intent, HID framing and logging; fake Tk/event loop.
Physical reader, focus, sound and scheduler still require the manual checklist.
"""
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import attendance_gui
import cli_entry
from app.employee_gui.button_state import ButtonState
from app.employee_gui.controller import AttendanceController
from app.employee_gui.operations import GuiOperations
from app.employee_gui.session import open_session
from app.employee_gui.supervisor import DUPLICATE, STARTUP_FAILURE
from app.infrastructure.cli_deployment import load_config
from app.infrastructure.system_clock import ClockMonitor
from scripts.employee_gui_hardware_test import (
    DB_NAME, SCENARIOS, prepare_run, verify, checked_run, checked_scenario,
    hold_lock, snapshot,
)
from test_employee_operations import OperationsWindow
from test_employee_rfid import T, UID

UNKNOWN = "0007654321"


class HardwareIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-hardware-test-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.run = prepare_run(UID, UNKNOWN, base=self.base)
        self.offset = 0
        clock = patch("app.services.attendance_service.ClockMonitor",
                      side_effect=lambda: ClockMonitor(T, 100.0))
        clock.start()
        self.addCleanup(clock.stop)

    def config(self, scenario):
        return load_config(self.run / scenario / "cli_config.json")

    def report(self, scenario, step=8):
        report = verify(self.run, scenario, step=step, base=self.base)
        self.assertTrue(report["evidence_pass"], report)
        return report

    @contextmanager
    def live(self, scenario):
        cfg = self.config(scenario)
        ops = GuiOperations(cfg, backup=False, sound=False)
        with open_session(cfg, runtime_scope=ops.logging_scope) as session:
            ops.start(session)
            w = OperationsWindow(ops)
            w.root.bindtags.return_value = (".", "Tk", "all")
            w.root.tk.call.return_value = "win32"
            w.root.winfo_children.return_value = []
            controller = AttendanceController(w, session, operations=ops)
            try:
                yield session, w, controller
            finally:
                controller.close()
                ops.exit_code = 20 if controller.failed else 0

    def tag(self, w, c, action=None, *, raw=UID, offset=0, error=False):
        w.clock.return_value = 100.0 + offset
        if action:
            w.select(action)
        with patch("app.infrastructure.rfid_reader.capture_clock",
                   return_value=(T + offset, 100.0 + offset)):
            for digit in raw:
                self.assertEqual(c.input._key(SimpleNamespace(
                    char=digit, keysym=digit, state=0x8)), "break")
            self.assertEqual(c.input._key(SimpleNamespace(
                char="\r", keysym="Return", state=0x8)), "break")
        if c.future is not None:
            if error:
                with self.assertRaises(sqlite3.OperationalError):
                    c.future.result(timeout=10)
            else:
                c.future.result(timeout=10)
            c._poll()
        self.assertIs(w.selection.state, ButtonState.IDLE)

    def test_prepared_fixtures_are_isolated_and_no_overwrite(self):
        for scenario in SCENARIOS:
            _, db = checked_scenario(checked_run(self.run, base=self.base), scenario)
            self.assertEqual(db.exists(), scenario != "missing")
            if db.exists():
                self.assertEqual(self.config(scenario).mode, "HID")
                self.assertEqual(snapshot(db)["events"], [])
        other = prepare_run(UID, UNKNOWN, base=self.base)
        self.assertNotEqual(other, self.run)
        self.assertFalse(verify(self.run, "normal", step=1, base=self.base)["evidence_pass"])
        with self.assertRaises(ValueError):
            prepare_run(UID, UID, base=self.base)
        with self.assertRaises(ValueError):
            checked_run(self.base, base=self.base)

    def test_altered_config_is_rejected(self):
        path = self.run / "fault" / "cli_config.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["db_path"] = str(self.config("normal").db)
        path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(ValueError):
            hold_lock(self.run, base=self.base)

    def test_eight_normal_cases_over_real_hid_adapter_and_database(self):
        with self.live("normal") as (_, w, c):
            cases = [
                ("CHECK_IN", UID, 0, "출근 완료", "check_in"),
                (None, UID, 1, "버튼을 눌러주세요", "warning"),
                ("CHECK_IN", UID, 6, "이미 출근 상태", "warning"),
                ("CHECK_OUT", UID, 12, "퇴근 완료", "check_out"),
                (None, UID, 15, "버튼을 눌러주세요", "warning"),
                ("CHECK_OUT", UID, 18, "진행 중인 출근 기록이 없습니다", "warning"),
                (None, UID, 31, "버튼을 눌러주세요", "warning"),
                ("CHECK_IN", UNKNOWN, 37, "미등록 카드", "error"),
            ]
            for step, (action, raw, offset, message, level) in enumerate(cases, 1):
                with self.subTest(step=step):
                    if step == 7:
                        w.clock.return_value = 120.0
                        w.select("CHECK_IN")
                        self.assertEqual(w.selection.remaining(), 10)
                        w.clock.return_value = 129.9
                        self.assertFalse(w.selection.expire())
                        w.clock.return_value = 130.0
                        self.assertTrue(w.selection.expire())
                    self.tag(w, c, action, raw=raw, offset=offset)
                    self.assertIn(message, w.logs[-1][0])
                    self.assertEqual(w.logs[-1][1]["level"], level)
                    self.assertFalse(c.failed)
                    self.report("normal", step)
            self.assertEqual(w.sounds, ["CHECK_IN", "REVIEW", "REVIEW", "CHECK_OUT",
                                         "REVIEW", "REVIEW", "REVIEW", "UNREGISTERED"])
        self.assertEqual(self.report("normal")["journal"], "CLEAN")

    def test_overnight_crossing_with_controlled_clock(self):
        with self.live("overnight") as (_, w, c):
            self.tag(w,c,"CHECK_IN")
            self.tag(w,c,"CHECK_OUT",offset=900)
            self.assertEqual(w.logs[-1][1]["level"],"check_out")
        self.report("overnight")

    def test_actual_sqlite_busy_does_not_show_success(self):
        with self.live("fault") as (session,w,c):
            # Reduce only this temporary connection's timeout for fast tests.
            session.executor.submit(lambda: session.conn.execute("PRAGMA busy_timeout=50")).result()
            with closing(sqlite3.connect(self.config("fault").db)) as locker:
                locker.execute("BEGIN IMMEDIATE")
                try:
                    self.tag(w,c,"CHECK_IN",error=True)
                    self.assertTrue(w.blocked)
                    self.assertTrue(c.failed)
                    self.assertEqual(w.sounds,["ERROR"])
                    self.assertEqual(w.logs[-1][1]["level"],"error")
                    self.assertIn("DB_BUSY",w.logs[-1][0])
                finally:
                    locker.rollback()
        self.report("fault")

    def test_fault_lock_helper_releases_without_writes(self):
        db=self.config("fault").db
        def check_locked(_seconds):
            with closing(sqlite3.connect(db,timeout=.05)) as conn:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("BEGIN IMMEDIATE")
        with patch("scripts.employee_gui_hardware_test.time.sleep",side_effect=check_locked), redirect_stdout(io.StringIO()):
            hold_lock(self.run,seconds=20,base=self.base)
        with closing(sqlite3.connect(db,timeout=.05)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.rollback()
        self.assertEqual(snapshot(db)["events"],[])

    def test_missing_db_startup_does_not_create_database(self):
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            code=attendance_gui.main(["--config",str(self.run/"missing"/"cli_config.json")])
        self.assertEqual(code,STARTUP_FAILURE)
        self.report("missing")

    def test_cli_gui_exclusion_both_directions_and_real_cli_log(self):
        cfg=self.config("locks")
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            with self.live("locks"):
                self.assertEqual(cli_entry.worker(cfg),DUPLICATE)
            # Use the actual CLI main and its plain reader. During its real
            # locked session attempt a GUI launch and then signal EOF.
            def reader(_prompt):
                self.assertEqual(attendance_gui.main(["--config",str(self.run/"locks"/"cli_config.json")]),DUPLICATE)
                raise EOFError
            with patch("builtins.input",side_effect=reader):
                self.assertEqual(cli_entry.worker(cfg),0)
        self.report("locks")


if __name__ == "__main__":
    unittest.main()
