"""STEP16.3.5: real SQLite, file logs, snapshot worker, clock and sound tests."""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, Mock, patch
import json
import sqlite3
import tempfile
import time
import unittest

import attendance_gui

from app.employee_gui.controller import AttendanceController
from app.employee_gui.operations import GuiOperations, LoggingInitError
from app.employee_gui.operational_feedback import OperationalFeedback
from app.employee_gui.session import open_session
from app.employee_gui.rfid_input import CardFrame
from app.infrastructure.cli_deployment import load_config, CrashJournal
from app.infrastructure.rfid_reader import parse_rfid_input
from app.infrastructure.system_clock import ClockMonitor, local_datetime
from app.services.backup_service import backup_root, verify_snapshot
from app.models.attendance_result import AttendanceResult
from app.repositories.clock_state_repository import ClockStateRepository
from app.employee_gui.log_buffer import LogBuffer
from app.employee_gui.log_view import LEVEL_COLORS
from test_employee_rfid import FakeWindow, UID, T, ROOT


class ImmediateThread:
    """Deterministic test-only worker."""
    def __init__(self, *, target, **kwargs):
        self.target = target
    def start(self):
        self.target()
    def join(self, timeout=None):
        pass


class AudioTests(unittest.TestCase):
    def test_result_patterns_are_delegated_and_click_is_short(self):
        player, beep = Mock(return_value=True), Mock()
        audio = OperationalFeedback(player=player, beep=beep, thread_factory=ImmediateThread)
        self.addCleanup(audio.close)
        self.assertTrue(audio.request())
        beep.assert_called_once_with(1400,55)
        for outcome in ("CHECK_IN","CHECK_OUT","DUPLICATE","REVIEW","INVALID","ERROR"):
            self.assertTrue(audio.request_result(outcome))
        self.assertEqual([c.args[0] for c in player.call_args_list],
                         ["CHECK_IN","CHECK_OUT","DUPLICATE","REVIEW","INVALID","ERROR"])
        self.assertFalse(audio.busy)

    def test_disabled_never_creates_audio_thread(self):
        factory = Mock()
        audio = OperationalFeedback(enabled=False, thread_factory=factory)
        self.assertFalse(audio.request())
        self.assertFalse(audio.request_result("CHECK_IN"))
        factory.assert_not_called()

    def test_failure_warns_once_and_disables_audio(self):
        player = Mock(return_value=False)
        warning = Mock()
        audio = OperationalFeedback(player=player, warning=warning, thread_factory=ImmediateThread)
        audio.request_result("CHECK_OUT")
        self.assertTrue(audio.take_warning())
        self.assertFalse(audio.take_warning())
        self.assertFalse(audio.request())
        self.assertFalse(audio.request_result("ERROR"))
        player.assert_called_once_with("CHECK_OUT",enabled=True)
        warning.assert_called_once_with("SOUND_UNAVAILABLE")

    def test_serialized_click_and_result_no_overlap(self):
        started, release, finished = Event(), Event(), Event()
        calls = []
        def beep(*_args):
            calls.append("click-start")
            started.set()
            if not release.wait(5):
                raise RuntimeError("fixture timeout")
            calls.append("click-end")
        def player(outcome, **_kw):
            calls.append(outcome)
            finished.set()
            return True
        audio = OperationalFeedback(beep=beep,player=player)
        self.addCleanup(audio.close)
        self.addCleanup(release.set)
        self.assertTrue(audio.request())
        self.assertTrue(started.wait(3))
        self.assertFalse(audio.request())
        self.assertTrue(audio.request_result("CHECK_IN"))
        self.assertEqual(calls,["click-start"])
        release.set()
        self.assertTrue(finished.wait(3))
        audio.join()
        self.assertEqual(calls,["click-start","click-end","CHECK_IN"])

    def test_bounded_queue_does_not_retry_attendance(self):
        started, release = Event(), Event()
        calls = []
        def player(outcome, **_kw):
            calls.append(outcome)
            if not release.is_set():
                started.set()
                release.wait(5)
            return True
        warning=Mock()
        audio=OperationalFeedback(player=player,warning=warning,max_pending=1)
        self.addCleanup(audio.close)
        self.addCleanup(release.set)
        self.assertTrue(audio.request_result("CHECK_IN"))
        self.assertTrue(started.wait(3))
        self.assertTrue(audio.request_result("CHECK_OUT"))
        self.assertFalse(audio.request_result("REVIEW"))
        self.assertFalse(audio.request_result("ERROR"))
        warning.assert_called_once_with("SOUND_QUEUE_FULL")
        self.assertTrue(audio.take_warning())
        release.set()
        audio.join(3)
        self.assertEqual(calls,["CHECK_IN","CHECK_OUT"])


class ResultPresentationTests(unittest.TestCase):
    def test_colors_name_and_committed_timestamp(self):
        w = FakeWindow()
        controller = AttendanceController(w,Mock(),input_factory=Mock())
        expected = {"CHECK_IN":"check_in","CHECK_OUT":"check_out","REVIEW":"warning",
                    "DUPLICATE":"warning","INVALID":"error","UNREGISTERED":"error","INACTIVE":"error"}
        for outcome,level in expected.items():
            controller._show_result(AttendanceResult("e",outcome,T,employee_name="테스트직원"))
            text, opts = w.logs[-1]
            self.assertIn("테스트직원",text)
            self.assertEqual(opts,{"level":level,"timestamp":T})
        self.assertNotEqual(LEVEL_COLORS["check_in"],LEVEL_COLORS["check_out"])
        self.assertNotEqual(LEVEL_COLORS["error"],LEVEL_COLORS["warning"])

    def test_clock_suspect_takes_precedence(self):
        w = FakeWindow()
        controller = AttendanceController(w,Mock(),input_factory=Mock())
        controller._show_result(AttendanceResult("e","REVIEW",T,"MANUAL_TEST_ONLY",
                                                 clock_quality="SUSPECT"))
        self.assertIn("시스템 시각 이상",w.logs[-1][0])
        self.assertEqual(w.logs[-1][1]["level"],"warning")

    def test_screen_buffer_keeps_last_200_logical_lines(self):
        b=LogBuffer()
        for i in range(250):
            b.append(f"행 {i}\n개행", level="check_in", timestamp=T)
        self.assertEqual(len(b.entries),200)
        self.assertIn("행 50",b.entries[0].line)
        self.assertIn("행 249",b.entries[-1].line)
        self.assertTrue(all("\n" not in row.line for row in b.entries))
        self.assertTrue(b.entries[-1].stamp.startswith(local_datetime(T).strftime("%Y-%m-%d")))


class OperationsWindow(FakeWindow):
    def __init__(self, ops):
        super().__init__()
        self.ops = ops
        self.statuses = []
        self.sounds = []
    def set_operating_status(self,message):
        self.statuses.append(message)
    def play_result_sound(self,outcome):
        self.sounds.append(outcome)
        self.ops.audio.request_result(outcome)


class OperationsIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-1635-")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.db = self.path/"attendance.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.executescript("""
            INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test');
            INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Test');
            INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('a','a','TEST','Test');
            INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E','테스트직원','2020-01-01');
            INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('c','b','0001234567','001');
            INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,'a');
            """)
        path=self.path/"cli_config.json"
        path.write_text(json.dumps({"db_path":"attendance.db","branch_code":"BR","device_code":"DEV",
                                     "mode":"HID","backup_interval_minutes":60,"backup_keep":2}),encoding="utf-8")
        self.config=load_config(path)
        self.journal=CrashJournal(self.config.journal)
        self.offset=self.mono_offset=0
        cp=patch("app.services.attendance_service.ClockMonitor",side_effect=lambda:ClockMonitor(T,100.0))
        cp.start()
        self.addCleanup(cp.stop)

    def count(self,table):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def logs(self,name="attendance.log"):
        return (self.config.logs/name).read_text(encoding="utf-8")

    def parse(self,raw,*,input_source):
        with patch("app.infrastructure.rfid_reader.capture_clock",
                   return_value=(T+self.offset,100.0+self.mono_offset)):
            return parse_rfid_input(raw,input_source=input_source)

    @contextmanager
    def live(self, *, backup=False, sound=False, **kwargs):
        ops=GuiOperations(self.config,backup=backup,sound=sound,**kwargs)
        with open_session(self.config,runtime_scope=ops.logging_scope) as session:
            ops.start(session)
            w=OperationsWindow(ops)
            c=AttendanceController(w,session,parser=self.parse,input_factory=Mock(),operations=ops)
            try:
                yield ops,session,w,c
            finally:
                c.close()
                ops.exit_code=1 if c.failed or session.pending is not None else 0

    def tag(self,w,c,action=None,*,raw=UID,offset=0,mono_offset=None):
        self.offset=offset
        self.mono_offset=offset if mono_offset is None else mono_offset
        if action:
            w.select(action)
        c.handle_frame(CardFrame(raw,w.intent_token))
        if c.future is not None:
            try:
                c.future.result(timeout=8)
            except Exception:
                pass
            c._poll()

    def wait_backup(self,ops,state,timeout=8):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            with ops._lock:
                if ops._backup_state == state:
                    return
            time.sleep(0.02)
        self.fail(f"Backup state not reached: {state}")

    def test_actual_checkin_checkout_logs_and_unselected_retag(self):
        with self.live() as (ops,session,w,c):
            self.tag(w,c)
            self.assertEqual(self.count("attendance_events"),0)
            self.tag(w,c,"CHECK_IN")
            self.assertIn("테스트직원 | 출근 완료",w.logs[-1][0])
            self.assertEqual(w.logs[-1][1],{"level":"check_in","timestamp":T})
            self.tag(w,c,"CHECK_OUT",offset=3600)
            self.assertEqual(w.logs[-1][1],{"level":"check_out","timestamp":T+3600})
            self.tag(w,c,offset=3605)
            self.assertEqual(self.count("attendance_events"),2)
            self.assertEqual(self.count("attendance_records"),1)
            self.assertEqual(w.sounds,["REVIEW","CHECK_IN","CHECK_OUT","REVIEW"])
        logs=self.logs()
        self.assertEqual(logs.count("TAG_COMMITTED"),2)
        self.assertEqual(logs.count("reason=NO_SELECTION"),2)
        self.assertIn("APP_START step=16.3.6",logs)
        self.assertIn("APP_STOP frontend=GUI exit_code=0",logs)
        self.assertNotIn(UID,logs)
        self.assertNotIn("테스트직원",logs)
        self.assertNotIn("\x1b",logs)
        self.assertEqual(self.logs("error.log"),"")
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_backup_snapshot_while_waiting_and_status(self):
        with self.live(backup=True) as (ops,session,w,c):
            self.wait_backup(ops,"OK")
            ops.poll(w)
            self.assertIn("백업: 정상",w.statuses[-1])
            self.assertTrue(any("자동 백업 완료" in text for text,_ in w.logs))
            folders=list(backup_root(self.db,self.config.backups).glob("snapshot-*"))
            self.assertEqual(len(folders),1)
            snapshot=verify_snapshot(folders[0])
            self.assertGreater(snapshot.size_bytes,0)
            self.assertEqual(self.count("attendance_events"),0)
            self.tag(w,c,"CHECK_IN")
            self.assertEqual(self.count("attendance_records"),1)
        self.assertIn("BACKUP_OK", self.logs())
        self.assertFalse(ops.backup_worker.thread.is_alive())

    def test_backup_failure_is_visible_and_does_not_block_attendance(self):
        with patch("app.infrastructure.backup_worker.create_snapshot",side_effect=OSError("private path")):
            with self.live(backup=True) as (ops,session,w,c):
                self.wait_backup(ops,"FAILED")
                ops.poll(w)
                self.assertIn("실패",w.statuses[-1])
                self.assertTrue(any("자동 백업 실패" in text for text,_ in w.logs))
                self.tag(w,c,"CHECK_IN")
                self.assertEqual(self.count("attendance_records"),1)
                self.assertFalse(c.failed)
        self.assertIn("BACKUP_FAILED",self.logs("error.log"))
        self.assertNotIn("private path",self.logs("error.log"))

    def test_backup_start_failure_continues(self):
        with self.live(backup=True,backup_factory=Mock(side_effect=OSError("fixture"))) as (ops,session,w,c):
            self.assertIn("백업: 시작 실패",w.statuses[-1])
            self.tag(w,c,"CHECK_IN")
            self.assertEqual(self.count("attendance_records"),1)
        self.assertIn("BACKUP_START_FAILED",self.logs("error.log"))

    def test_clock_drift_persists_hold_and_displays_warning(self):
        with self.live() as (ops,session,w,c):
            self.tag(w,c,"CHECK_IN",offset=60,mono_offset=0)
            self.assertEqual(self.count("attendance_events"),1)
            self.assertEqual(self.count("attendance_records"),0)
            self.assertEqual(w.logs[-1][1]["level"],"warning")
            self.assertIn("시스템 시각 이상",w.logs[-1][0])
            ops.poll(w)
            self.assertIn("SUSPECT",w.statuses[-1])
        self.assertIn("clock=SUSPECT",self.logs())
        self.assertIn("CLOCK_HOLD_ACTIVE",self.logs())
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(ClockStateRepository(conn,"d").get_hold(),"CLOCK_DRIFT")
        with self.live() as (ops,session,w,c):
            self.assertTrue(session.initial_clock_hold)
            self.assertIn("SUSPECT",w.statuses[-1])

    def test_db_write_failure_blocks_and_keeps_journal(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TRIGGER fail_gui BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'private detail'); END")
            conn.commit()
        with self.live() as (ops,session,w,c):
            self.tag(w,c,"CHECK_IN")
            self.assertTrue(c.failed)
            self.assertTrue(w.blocked)
            self.assertEqual(self.count("attendance_events"),0)
            self.assertEqual(self.count("attendance_records"),0)
            self.assertEqual(self.journal.read(),"IN_FLIGHT")
            self.assertIn("DB_CONSTRAINT",w.logs[-1][0])
            self.assertEqual(w.sounds[-1],"ERROR")
            ops.poll(w)
            self.assertIn("DB: 확인 필요",w.statuses[-1])
            self.tag(w,c)
            self.assertEqual(self.count("attendance_events"),0)
        self.assertIn("commit=UNKNOWN",self.logs("error.log"))
        self.assertNotIn("private detail",self.logs("error.log"))
        self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_postcommit_failure_logs_once_and_preserves_record(self):
        with self.live() as (ops,session,w,c):
            with patch.object(session.service.guard,"remember",side_effect=RuntimeError("private detail")):
                self.tag(w,c,"CHECK_IN")
            self.assertTrue(c.failed)
            self.assertEqual(self.count("attendance_records"),1)
            self.assertTrue(any("출근 완료" in text for text,_ in w.logs))
            self.assertEqual(w.sounds,["ERROR"])
        self.assertEqual(self.logs().count("TAG_COMMITTED"),1)
        self.assertIn("commit=YES",self.logs("error.log"))
        self.assertIn("POST_COMMIT_STATE",self.logs("error.log"))
        self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_screen_output_failure_after_commit_never_replays(self):
        with self.live() as (ops,session,w,c):
            append=w.append_log
            def fail_output(message,**kwargs):
                if kwargs.get("level")=="check_in":
                    raise RuntimeError("fixture")
                append(message,**kwargs)
            w.append_log=fail_output
            self.tag(w,c,"CHECK_IN")
            self.assertTrue(c.failed)
            self.assertEqual(self.count("attendance_records"),1)
            self.assertEqual(w.sounds,["ERROR"])
            self.assertEqual(self.journal.read(),"IN_FLIGHT")
        self.assertEqual(self.logs().count("TAG_COMMITTED"),1)
        self.assertIn("phase=OUTPUT",self.logs("error.log"))

    def test_log_write_failed_warning_once_and_attendance_continues(self):
        with self.live() as (ops,session,w,c):
            handler=next(h for h in ops.logger.handlers if hasattr(h,"write_failed"))
            handler.write_failed=True
            ops.poll(w)
            ops.poll(w)
            warns=[msg for msg,_ in w.logs if "시스템 파일 로그 기록 실패" in msg]
            self.assertEqual(len(warns),1)
            self.assertIn("파일 로그: 오류",w.statuses[-1])
            self.tag(w,c,"CHECK_IN")
            self.assertEqual(self.count("attendance_records"),1)
            self.assertFalse(c.failed)

    def test_result_sound_failure_does_not_undo_commit(self):
        player=Mock(return_value=False)
        def factory(**kwargs):
            return OperationalFeedback(player=player,thread_factory=ImmediateThread,**kwargs)
        with self.live(sound=True,audio_factory=factory) as (ops,session,w,c):
            self.tag(w,c,"CHECK_IN")
            self.assertTrue(ops.audio.take_warning())
            self.assertEqual(self.count("attendance_records"),1)
            self.assertFalse(c.failed)
            self.assertEqual(self.journal.read(),"IDLE")
        self.assertIn("SOUND_UNAVAILABLE",self.logs())

    def test_live_entrypoint_wires_operations_and_win32_input(self):
        # Actual run_live, actual adapter and real DB; only Tk surface mocked.
        root=MagicMock()
        root.tk.call.return_value="win32"
        root.bindtags.return_value=(".", "Tk", "all")
        root.winfo_children.return_value=[]
        seen={}
        class Window(FakeWindow):
            def set_operating_status(self,message):
                self.operating_status=message
            def play_result_sound(self,outcome):
                self.feedback.request_result(outcome)
        def window_factory(received_root, **kwargs):
            self.assertIs(root,received_root)
            w=Window()
            w.root=root
            w.feedback=kwargs["feedback"]
            self.assertEqual(kwargs["operating_status"],"시스템 상태 확인 중")
            self.assertFalse(kwargs["sound"])
            seen["window"]=w
            return w
        def controller_factory(w,session,**kwargs):
            c=AttendanceController(w,session,**kwargs)
            seen["controller"]=c
            return c
        def loop():
            from types import SimpleNamespace
            w,c=seen["window"],seen["controller"]
            w.select("CHECK_IN")
            for digit in UID:
                c.input._key(SimpleNamespace(char=digit,keysym=digit,state=0x8))
            c.input._key(SimpleNamespace(char="\r",keysym="Return",state=0x8))
            self.assertEqual(c.future.result(timeout=8).outcome,"CHECK_IN")
            c._poll()
            self.assertIn("출근 완료",w.logs[-1][0])
            c.close()
        root.mainloop.side_effect=loop
        from types import SimpleNamespace
        args=SimpleNamespace(config=str(self.config.path),no_sound=True,no_auto_backup=True)
        with patch("app.employee_gui.main_window.EmployeeAttendanceWindow",side_effect=window_factory), \
             patch("app.employee_gui.controller.AttendanceController",side_effect=controller_factory), \
             patch("app.infrastructure.rfid_reader.capture_clock",return_value=(T,100.0)):
            self.assertEqual(attendance_gui.run_live(root,args),0)
        self.assertEqual(self.count("attendance_records"),1)
        self.assertIn("BACKUP_DISABLED",self.logs())
        self.assertIn("TAG_COMMITTED",self.logs())
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_startup_logging_failure_before_db_session(self):
        ops=GuiOperations(self.config,sound=False,backup=False)
        with patch("app.employee_gui.operations.configure_logging",side_effect=PermissionError("fixture")), \
             patch("app.employee_gui.session._open_locked_session") as inner:
            with self.assertRaises(LoggingInitError):
                with open_session(self.config,runtime_scope=ops.logging_scope):
                    self.fail("should fail before DB")
            inner.assert_not_called()
        self.assertEqual(self.count("attendance_events"),0)
        self.assertIsNone(self.journal.read())

    def test_startup_db_error_logged_without_success(self):
        config=replace(self.config,device="missing")
        ops=GuiOperations(config,sound=False,backup=False)
        with self.assertRaises(Exception):
            with open_session(config,runtime_scope=ops.logging_scope):
                self.fail("invalid device should fail")
        self.assertIn("phase=STARTUP",self.logs("error.log"))
        self.assertNotIn("DB_READY",self.logs())
        self.assertEqual(self.count("attendance_events"),0)


if __name__ == "__main__":
    unittest.main()
