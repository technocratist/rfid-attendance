"""STEP16.3.6 process-level lock, crash and SQLite recovery regression tests.

All kills target test-only subprocesses. All attendance data is synthetic.
The actual Tk window is only used by existing real-display tests; the process
harness uses the real DB session, attendance service and pure button state.
"""
from contextlib import closing, redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import attendance_gui
import cli_entry
from app.employee_gui.button_state import ButtonState, SelectionState
from app.employee_gui.session import open_session
from app.employee_gui.supervisor import (supervise, diagnose, worker_command,
    DUPLICATE, STARTUP_FAILURE, RECOVERY_REQUIRED, CONTROLLED_FAILURE)
from app.infrastructure.attendance_recovery import RecoveryRequired
from app.infrastructure.cli_deployment import CrashJournal, load_config
from app.infrastructure.rfid_reader import parse_rfid_input
from scripts.windows_autostart import instance_lock, AlreadyRunning, main as legacy_main

ROOT = Path(__file__).resolve().parents[1]
UID = "0001234567"

CHILD = r"""
import os, sys, time
from pathlib import Path
from app.infrastructure.cli_deployment import load_config
from app.employee_gui.session import open_session
from app.employee_gui.button_state import SelectionState, ButtonState
from app.infrastructure.rfid_reader import parse_rfid_input
cfg = load_config(sys.argv[1])
stage, marker = sys.argv[2], Path(sys.argv[3])
def barrier():
    marker.write_text(stage, encoding="ascii")
    time.sleep(30)
    raise RuntimeError("Test barrier timed out")
with open_session(cfg, supervised=True) as session:
    selection = SelectionState()
    assert selection.state == ButtonState.IDLE
    if stage == "restart":
        assert selection.selected_action is None
        marker.write_text("RESET", encoding="ascii")
    elif stage == "idle_crash":
        selection.click("CHECK_OUT")
        os._exit(91)
    elif stage == "idle_hold":
        selection.click("CHECK_IN")
        barrier()
    else:
        action = "CHECK_OUT" if stage.startswith("checkout_") else "CHECK_IN"
        selection.click(action)
        assert selection.begin_processing().action == action
        stage_in_transaction = stage.endswith("before_commit")
        if stage_in_transaction:
            old = session.service._process
            def before_commit(*args, **kwargs):
                result = old(*args, **kwargs)
                barrier()
                return result
            session.service._process = before_commit
        scan = parse_rfid_input("0001234567", input_source="HID")
        future = session.submit(scan, action=action)
        result = future.result(timeout=15)
        assert result.outcome == action, result
        if stage.endswith("after_commit"):
            barrier()
        session.acknowledge(future)
"""

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-gui-recovery-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "attendance.db"
        self.path = self.root / "cli_config.json"
        self.marker = self.root / "barrier"
        self.data = dict(db_path=str(self.db), branch_code="BR", device_code="DEV",
                         mode="HID", restart_limit=2, restart_delay_seconds=1, no_sound=True)
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT / "app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.executescript("""
                INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test');
                INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Test');
                INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('a','a','TEST','Test');
                INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E','Test Employee','2020-01-01');
                INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('c','b','0001234567','001');
                INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,'a');
            """)
        self.cfg = load_config(self.path)
        self.journal = CrashJournal(self.cfg.journal)

    def query(self, sql):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def counts(self):
        return (self.query("SELECT count(*) FROM attendance_events")[0][0],
                self.query("SELECT count(*) FROM attendance_records")[0][0])

    def child(self, stage):
        proc = subprocess.Popen([sys.executable, "-u", "-c", CHILD, str(self.path),
                                 stage, str(self.marker)], cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=10)

    def barrier(self, stage):
        self.marker.unlink(missing_ok=True)
        proc = self.child(stage)
        deadline = time.monotonic() + 10
        while not self.marker.exists():
            if proc.poll() is not None:
                self.fail(f"worker exited before barrier: {proc.communicate()}")
            if time.monotonic() >= deadline:
                self.fail("worker did not reach barrier")
            time.sleep(.02)
        return proc

    def fake_supervisor(self, codes, **kwargs):
        children, sleeps, commands = [], [], []
        def spawn(cmd, **_kw):
            commands.append(cmd)
            self.assertIn("--worker", cmd)
            # Parent runtime lock persists over all retries.
            with self.assertRaises(AlreadyRunning):
                with instance_lock(self.cfg.runtime_lock):
                    self.fail("runtime lock missing")
            proc = Mock(pid=len(children)+100)
            proc.wait.return_value = codes[len(children)]
            children.append(proc)
            return proc
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            code = supervise(self.cfg, spawn=spawn, sleep=sleeps.append, **kwargs)
        return code, commands, sleeps

    def test_normal_close_never_restarts(self):
        code, commands, sleeps = self.fake_supervisor([0])
        self.assertEqual((code,len(commands),sleeps),(0,1,[]))

    def test_controlled_stops_never_restart(self):
        for exit_code in (130, DUPLICATE, STARTUP_FAILURE, RECOVERY_REQUIRED, CONTROLLED_FAILURE):
            with self.subTest(exit_code=exit_code):
                code, cmds, sleeps = self.fake_supervisor([exit_code])
                self.assertEqual((code,len(cmds),sleeps),(exit_code,1,[]))

    def test_crash_limit_and_ack_only_first_attempt(self):
        code, commands, sleeps = self.fake_supervisor([91,92,93], acknowledge=True,
                                                       no_sound=True,no_auto_backup=True)
        self.assertEqual(code, CONTROLLED_FAILURE)
        self.assertEqual(sleeps,[1,1])
        self.assertIn("--ack-recovery",commands[0])
        self.assertNotIn("--ack-recovery",commands[1])
        for cmd in commands:
            self.assertIn("--no-sound",cmd)
            self.assertIn("--no-auto-backup",cmd)
            self.assertIn(self.cfg.fingerprint,cmd)

    def test_actual_subprocess_idle_crash_restarts_and_resets_selection(self):
        stages = iter(["idle_crash", "restart"])
        calls = []
        def spawn(_cmd, **_kw):
            stage = next(stages)
            calls.append(stage)
            return self.child(stage)
        self.assertEqual(supervise(self.cfg, spawn=spawn, sleep=lambda _:None),0)
        self.assertEqual(calls,["idle_crash","restart"])
        self.assertEqual(self.marker.read_text(),"RESET")
        self.assertEqual(self.journal.read(),"CLEAN")
        self.assertEqual(self.counts(),(0,0))

    def test_duplicate_gui_and_cli_while_worker_active(self):
        proc = self.barrier("idle_hold")
        try:
            self.assertEqual(supervise(self.cfg, spawn=Mock(side_effect=AssertionError)),DUPLICATE)
            with self.assertRaises(AlreadyRunning):
                with open_session(self.cfg): self.fail()
            self.assertEqual(cli_entry.worker(self.cfg,cli_main=Mock(side_effect=AssertionError)),DUPLICATE)
            args=["--db",str(self.db),"--branch-code","BR","--device-code","DEV"]
            p=subprocess.run([sys.executable,str(ROOT/"attendance_cli.py"),*args,"--hid",
                "--no-sound","--no-auto-backup"],input="",capture_output=True,text=True,
                cwd=ROOT,timeout=10)
            self.assertEqual(p.returncode,DUPLICATE,p.stderr)
            self.assertEqual(legacy_main(args+["--mode","HID"],console_check=lambda:True,
                         cli_main=Mock(side_effect=AssertionError),runtime_dir=self.root/"legacy"),DUPLICATE)
            # Separate configuration root, same canonical DB path.
            other=self.root/"other"; other.mkdir()
            alt=other/"cli_config.json"; alt.write_text(json.dumps(self.data),encoding="utf-8")
            self.assertEqual(supervise(load_config(alt),spawn=Mock(side_effect=AssertionError)),DUPLICATE)
        finally:
            self.stop(proc)
        self.assertEqual(self.journal.read(),"IDLE")
        with open_session(self.cfg):
            self.assertEqual(self.counts(),(0,0))
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_gui_rejected_while_cli_holds_db(self):
        def cli_main(_args, *, lifecycle):
            lifecycle("IDLE")
            self.assertEqual(supervise(self.cfg,spawn=Mock(side_effect=AssertionError)),DUPLICATE)
            return 0
        self.assertEqual(cli_entry.worker(self.cfg,cli_main=cli_main),0)
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_kill_before_commit_rolls_back_and_requires_ack(self):
        proc=self.barrier("before_commit")
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.stop(proc)
        self.assertEqual(self.counts(),(0,0))
        self.assert_blocked_then_ack((0,0))

    def test_kill_after_commit_preserves_record_and_requires_ack(self):
        proc=self.barrier("after_commit")
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.assertEqual(self.counts(),(1,1))
        self.stop(proc)
        self.assert_blocked_then_ack((1,1))
        self.assertEqual(self.query("SELECT status FROM attendance_records"),[("OPEN",)])

    def test_kill_after_checkout_commit_preserves_checkout(self):
        with open_session(self.cfg) as session:
            f=session.submit(parse_rfid_input(UID,input_source="HID"),action="CHECK_IN")
            self.assertEqual(f.result(timeout=10).outcome,"CHECK_IN")
            session.acknowledge(f)
        # Real duplicate window is 3 seconds; wait until it expires.
        time.sleep(3.2)
        proc=self.barrier("checkout_after_commit")
        self.stop(proc)
        self.assert_blocked_then_ack((2,1))
        self.assertEqual(self.query("SELECT status FROM attendance_records"),[("COMPLETED",)])

    def assert_blocked_then_ack(self, counts):
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.assertEqual(supervise(self.cfg,spawn=Mock(side_effect=AssertionError)),RECOVERY_REQUIRED)
        self.assertEqual(cli_entry.worker(self.cfg,cli_main=Mock(side_effect=AssertionError)),RECOVERY_REQUIRED)
        with self.assertRaises(RecoveryRequired):
            with open_session(self.cfg): self.fail()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(diagnose(self.cfg),RECOVERY_REQUIRED)
        report=json.loads(out.getvalue())
        self.assertTrue(report["integrity_ok"])
        self.assertTrue(report["operator_review_required"])
        self.assertEqual(report["foreign_key_violations"],0)
        self.assertEqual(self.counts(),counts)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        with open_session(self.cfg, acknowledge=True):
            self.assertEqual(self.counts(),counts)
            self.assertIsNone(SelectionState().selected_action)
        self.assertEqual(self.journal.read(),"CLEAN")
        self.assertEqual(self.counts(),counts)

    def test_submit_failure_keeps_durable_inflight(self):
        with open_session(self.cfg) as session:
            scan=parse_rfid_input(UID,input_source="HID")
            with patch.object(session.executor,"submit",side_effect=RuntimeError("queue failure")):
                with self.assertRaises(RuntimeError):
                    session.submit(scan,action="CHECK_IN")
            self.assertIsNone(session.pending)
            self.assertEqual(self.journal.read(),"IN_FLIGHT")
            with self.assertRaises(RuntimeError):
                session.submit(scan,action="CHECK_IN")
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.assertEqual(self.counts(),(0,0))

    def test_ack_does_not_bypass_clock_hold_or_change_journal(self):
        self.journal.write("IN_FLIGHT")
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",
                         ("clock_hold:d",json.dumps("TEST")))
        with self.assertRaises(RecoveryRequired):
            with open_session(self.cfg,acknowledge=True): self.fail()
        self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_config_changed_worker_rejects_before_tk(self):
        with patch("tkinter.Tk") as factory, redirect_stderr(io.StringIO()):
            self.assertEqual(attendance_gui.main(["--config",str(self.path),"--worker",
                 "--worker-config-sha256","bad"]),STARTUP_FAILURE)
            factory.assert_not_called()

    def test_live_gui_callback_failure_stops_input_without_retry(self):
        from test_employee_rfid import FakeWindow
        from unittest.mock import MagicMock
        root = MagicMock()
        root.tk.call.return_value = "win32"
        root.bindtags.return_value = (".", "Tk", "all")
        root.winfo_children.return_value = []
        class Window(FakeWindow):
            def set_operating_status(self, _message): pass
            def play_result_sound(self, _outcome): pass
        window=Window()
        window.root=root
        def loop():
            root.report_callback_exception(RuntimeError, RuntimeError("fixture"), None)
            self.assertTrue(window.blocked)
            root.protocol.call_args.args[1]()
        root.mainloop.side_effect=loop
        args=SimpleNamespace(config=str(self.path),no_sound=True,no_auto_backup=True)
        with patch("app.employee_gui.main_window.EmployeeAttendanceWindow",return_value=window):
            self.assertEqual(attendance_gui.run_live(root,args), CONTROLLED_FAILURE)
        self.assertEqual(self.counts(),(0,0))
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_diagnose_does_not_open_tk_or_write_journal(self):
        with patch("tkinter.Tk") as factory,redirect_stdout(io.StringIO()) as out:
            self.assertEqual(attendance_gui.main(["--config",str(self.path),"--diagnose"]),0)
            factory.assert_not_called()
        self.assertIsNone(json.loads(out.getvalue())["packaged_recovery_state"])
        self.assertFalse(self.cfg.journal.exists())
        self.assertEqual(self.counts(),(0,0))

    def test_supervisor_stops_on_crash_inflight_without_relaunch(self):
        def spawn(_cmd, **_kw):
            self.journal.write("IN_FLIGHT")
            return Mock(pid=100,wait=Mock(return_value=91))
        with redirect_stderr(io.StringIO()),redirect_stdout(io.StringIO()):
            self.assertEqual(supervise(self.cfg, spawn=spawn, sleep=Mock(side_effect=AssertionError)),RECOVERY_REQUIRED)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")


if __name__ == "__main__":
    unittest.main()
