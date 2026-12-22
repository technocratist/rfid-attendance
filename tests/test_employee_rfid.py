"""STEP 16.3.4: HID framing, controller and real isolated SQLite worker tests."""
from concurrent.futures import Future
from contextlib import closing, redirect_stderr
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch
import json
import sqlite3
import tempfile
import unittest
import io
import tkinter as tk

import attendance_gui
from app.employee_gui.button_state import SelectionState, ButtonState
from app.employee_gui.controller import AttendanceController
from app.employee_gui.rfid_input import HIDBuffer, HIDInput, CardFrame
from app.employee_gui.session import open_session
from app.infrastructure.cli_deployment import load_config, CrashJournal, DeploymentError
from app.infrastructure.system_clock import ClockMonitor
from app.infrastructure.rfid_reader import parse_rfid_input
from app.models.exceptions import PostCommitStateError
from app.models.attendance_result import AttendanceResult
from scripts.windows_autostart import instance_lock, AlreadyRunning

ROOT=Path(__file__).resolve().parents[1]
T=int(datetime(2026,12,19,14,50,tzinfo=timezone.utc).timestamp())
UID="0001234567"


class HIDBufferTests(unittest.TestCase):
    def setUp(self):
        self.clock=Mock(return_value=100.0)
        self.b=HIDBuffer(monotonic=self.clock)

    def feed(self, text, token=1):
        for char in text:
            self.b.feed(char, token)

    def test_empty_enter_ignored_and_valid_uid_keeps_zeros(self):
        self.assertIsNone(self.b.enter(1))
        self.feed(UID)
        self.assertEqual(self.b.enter(1), CardFrame(UID,1))
        self.assertFalse(self.b.pending)

    def test_multiple_frames_independent(self):
        self.feed(UID)
        self.assertEqual(self.b.enter(1).raw_uid,UID)
        self.feed("ABC",2)
        self.assertEqual(self.b.enter(2),CardFrame("ABC",2))

    def test_frame_starts_idle_then_button_selected(self):
        self.feed("000",None)
        self.feed("123",1)
        frame=self.b.enter(1)
        self.assertIsNone(frame.intent)
        self.assertEqual(frame.error,"INTENT_CHANGED")

    def test_changed_same_direction_generation_rejected(self):
        self.feed("123",1)
        self.feed("4",3)
        self.assertEqual(self.b.enter(3).error,"INTENT_CHANGED")

    def test_change_after_final_character_before_enter(self):
        self.feed(UID)
        self.assertEqual(self.b.enter(2).error,"INTENT_CHANGED")

    def test_timeout_latches_to_enter_not_suffix(self):
        self.feed("0000")
        self.clock.return_value=102
        self.feed("123")
        self.assertEqual(self.b.enter(1).error,"UID_FRAME_TIMEOUT")
        self.feed(UID)
        self.assertEqual(self.b.enter(1), CardFrame(UID,1))

    def test_slow_terminator_refused(self):
        self.feed(UID)
        self.clock.return_value=102
        self.assertEqual(self.b.enter(1).error,"UID_FRAME_TIMEOUT")

    def test_length_limit_exact_boundary_and_overflow(self):
        self.feed("A"*128)
        self.assertIsNone(self.b.enter(1).error)
        self.feed("0"*129)
        f=self.b.enter(1)
        self.assertEqual(f.error,"UID_TOO_LONG")
        self.assertLessEqual(len(f.raw_uid),128)

    def test_invalidated_partial_not_reused(self):
        self.feed("123")
        self.b.invalidate()
        self.feed("ABC")
        self.assertEqual(self.b.enter(1).error,"INTERRUPTED_FRAME")


class HIDAdapterTests(unittest.TestCase):
    def setUp(self):
        self.root=MagicMock()
        self.root.bindtags.return_value=(".", "Tk", "all")
        self.root.tk.call.return_value="x11"
        self.root.winfo_children.return_value=[]
        self.token=Mock(return_value=1)
        self.seen=[]
        self.h=HIDInput(self.root,intent=self.token,on_frame=self.seen.append)
        self.addCleanup(self.h.close)

    def key(self, char="", key="0", state=0):
        return self.h._key(SimpleNamespace(char=char,keysym=key,state=state))

    def test_capture_bindtag_first_and_only_window(self):
        self.assertEqual(self.root.bindtags.call_args.args[0][0],self.h.tag)
        self.root.bind_class.assert_called_once()

    def test_digits_and_enter_consumed(self):
        for c in UID:
            self.assertEqual(self.key(c,c),"break")
        self.assertEqual(self.key("\r","Return"),"break")
        self.assertEqual(self.seen,[CardFrame(UID,1)])

    def use_backend(self, backend):
        self.h.close()
        self.root.tk.call.return_value=backend
        self.h=HIDInput(self.root,intent=self.token,on_frame=self.seen.append)
        self.addCleanup(self.h.close)

    def test_win32_reported_numlock_state_accepts_all_digits_and_enter(self):
        self.use_backend("win32")
        for raw in ("000123456", UID):
            for c in raw:
                self.assertEqual(self.key(c,c,state=0x8),"break")
            self.assertEqual(self.key("\r","Return",state=0x8),"break")
        self.assertEqual(self.seen,[CardFrame("000123456",1),CardFrame(UID,1)])

    def test_win32_numlock_off_and_caps_shift_combinations(self):
        self.use_backend("win32")
        for state in (0,0x1,0x2,0x8,0x9,0xa,0x20,0x28):
            for c in UID:
                self.key(c,c,state=state)
            self.key("\r","Return",state=state)
        self.assertEqual(self.seen,[CardFrame(UID,1)]*8)

    def test_win32_keypad_extended_enter_with_numlock(self):
        self.use_backend("win32")
        for c in UID:
            self.assertEqual(self.key("",f"KP_{c}",state=0x40008),"break")
        self.assertEqual(self.key("\r","KP_Enter",state=0x40008),"break")
        self.assertEqual(self.seen,[CardFrame(UID,1)])

    def test_win32_true_ctrl_and_alt_not_allowed_even_with_numlock(self):
        self.use_backend("win32")
        for state in (0x4,0xc,0x20000,0x20008,0x2000c):
            for c in UID:
                self.assertIsNone(self.key(c,c,state=state))
            self.assertIsNone(self.key("\r","Return",state=state))
        self.assertEqual(self.seen,[])

    def test_win32_true_modifier_invalidates_partial(self):
        self.use_backend("win32")
        for modifier in (0xc,0x20008):
            self.key("0","0",state=0x8)
            self.key("1","1",state=modifier)
            self.key("2","2",state=0x8)
            self.key("\r","Return",state=0x8)
        self.assertEqual([frame.error for frame in self.seen],
                         ["INTERRUPTED_FRAME","INTERRUPTED_FRAME"])

    def test_x11_mod1_still_blocks_alt_and_mod2_numlock_still_works(self):
        for c in UID:
            self.assertIsNone(self.key(c,c,state=0x8))
        self.assertIsNone(self.key("\r","Return",state=0x8))
        self.assertEqual(self.seen,[])
        for c in UID:
            self.assertEqual(self.key(c,c,state=0x10),"break")
        self.assertEqual(self.key("\r","Return",state=0x10),"break")
        self.assertEqual(self.seen,[CardFrame(UID,1)])

    def test_keypad_enter_and_empty_enter(self):
        self.key("\r","KP_Enter")
        self.assertEqual(self.seen,[])
        self.key("A","A")
        self.key("\r","KP_Enter")
        self.assertEqual(self.seen,[CardFrame("A",1)])

    def test_space_alone_and_modifier_not_card(self):
        self.assertIsNone(self.key(" ","space"))
        self.assertIsNone(self.key("","Shift_L"))
        self.assertEqual(self.key("A","A",state=1),"break")
        self.key("\r","Return")
        self.assertEqual(self.seen,[CardFrame("A",1)])

    def test_ctrl_shortcut_invalidates_partial(self):
        self.key("1","1")
        self.key("\x16","v",state=4)
        self.key("2","2")
        self.key("\r","Return")
        self.assertEqual(self.seen[0].error,"INTERRUPTED_FRAME")

    def test_focus_loss_invalidates_partial_but_child_focus_does_not(self):
        self.key("1","1")
        child=Mock(); child.winfo_toplevel.return_value=self.root
        self.root.focus_displayof.return_value=child
        self.h._check_focus()
        self.assertIsNone(self.h.buffer.error)
        self.root.focus_displayof.return_value=None
        self.h._check_focus()
        self.key("\r","Return")
        self.assertEqual(self.seen[0].error,"INTERRUPTED_FRAME")

    def test_native_focus_field_receives_direct_binding_without_duplicate_tag(self):
        self.h.close()
        field=MagicMock()
        field.bindtags.return_value=(".field", "Entry", ".", "all")
        field.winfo_children.return_value=[]
        self.root.winfo_children.return_value=[field]
        status=Mock()
        self.h=HIDInput(self.root,intent=self.token,on_frame=self.seen.append,
                        focus_widget=field,on_status=status)
        field.bind.assert_called_once_with("<KeyPress>",self.h._key,add="+")
        self.assertNotIn(self.h.tag,field.bindtags())
        self.h.focus()
        field.focus_set.assert_called_once()
        self.root.focus_force.assert_not_called()
        self.key("0","0")
        status.assert_called_with("RFID 문자 수신 중 · Enter 대기")
        self.key("\r","Return")
        self.assertEqual(self.seen,[CardFrame("0",1)])
        status.assert_called_with("RFID 입력 완료")

    def test_missing_char_numeric_keysym_and_keypad_recovery(self):
        self.key("","0")
        self.key("","KP_1")
        self.key("\r","Return")
        self.assertEqual(self.seen,[CardFrame("01",1)])

    def test_navigation_not_guessed_as_digits(self):
        self.key("0","0")
        self.key("","KP_Insert")
        self.key("\r","Return")
        self.assertEqual(self.seen[0].error,"INTERRUPTED_FRAME")

    def test_enter_without_uid_reports_status_but_no_frame(self):
        self.h.on_status=Mock()
        self.key("\r","Return")
        self.h.on_status.assert_called_with("Enter 수신 · UID 문자 없음")
        self.assertEqual(self.seen,[])

    def test_debug_does_not_print_uid(self):
        self.h.debug=Mock()
        self.key("9","9")
        self.key("\r","Return")
        self.h.debug.assert_any_call("KEY PRINTABLE state=0x0 char_len=1")
        self.h.debug.assert_any_call("KEY ENTER state=0x0 char_len=1")

    def test_focus_not_forced(self):
        self.h.focus()
        self.root.focus_set.assert_called_once()
        self.root.focus_force.assert_not_called()


class FakeWindow:
    """Real intent state with simulated UI and event loop."""
    def __init__(self):
        self.root=MagicMock()
        self.clock=Mock(return_value=100.0)
        self.selection=SelectionState(monotonic=self.clock)
        self.generation=0
        self.logs=[]
        self.blocked=False
        self.closed=False

    @property
    def intent_token(self):
        return self.generation if self.selection.selected_action and not self.blocked else None

    def set_selection_listener(self, callback):
        self.listener=callback

    def select(self,action):
        result=self.selection.click(action)
        self.generation+=1
        if result=="SELECTED": self.listener(action)

    def begin_processing(self):
        return self.selection.begin_processing()

    def finish_processing(self, req):
        return self.selection.finish_processing(req)

    def cancel_selection(self,message="cancel"):
        if self.selection.cancel():
            self.generation+=1
            self.append_log(message)

    def append_log(self,message,**kw):
        self.logs.append((message,kw))

    def block_input(self,message):
        self.blocked=True

    def close(self):
        self.closed=True


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.w=FakeWindow()
        self.session=Mock(input_source="HID")
        self.parser=Mock()
        self.controller=AttendanceController(self.w,self.session,parser=self.parser,input_factory=Mock())
        self.c=self.controller

    def frame(self, intent=None, error=None):
        return CardFrame(UID,intent,error)

    def submit(self,action="CHECK_IN"):
        self.w.select(action)
        f=Future()
        self.session.submit.return_value=f
        self.c.handle_frame(self.frame(self.w.intent_token))
        return f

    def test_unselected_does_not_even_parse_or_submit(self):
        self.c.handle_frame(self.frame())
        self.parser.assert_not_called()
        self.session.submit.assert_not_called()
        self.assertEqual(self.w.logs[-1][0],"버튼을 눌러주세요.")

    def test_explicit_request_only_after_selection(self):
        f=self.submit("CHECK_OUT")
        self.session.submit.assert_called_once_with(self.parser.return_value,action="CHECK_OUT")
        self.parser.assert_called_once_with(UID,input_source="HID")
        self.assertEqual(self.w.selection.state,ButtonState.PROCESSING)
        self.c.handle_frame(self.frame())
        self.session.submit.assert_called_once()
        f.set_result(AttendanceResult("x","CHECK_OUT",T,employee_name="Test"))
        self.c._poll()
        self.assertEqual(self.w.selection.state,ButtonState.IDLE)
        self.assertIn("퇴근 완료",self.w.logs[-1][0])
        self.session.acknowledge.assert_called_once_with(f)

    def test_changed_or_invalid_frames_never_submit(self):
        self.w.select("CHECK_IN")
        token=self.w.intent_token
        self.w.select("CHECK_OUT")
        self.c.handle_frame(self.frame(token))
        self.session.submit.assert_not_called()
        self.assertEqual(self.w.selection.state,ButtonState.IDLE)
        self.w.select("CHECK_IN")
        self.c.handle_frame(self.frame(self.w.intent_token,"UID_TOO_LONG"))
        self.session.submit.assert_not_called()
        self.assertEqual(self.w.selection.state,ButtonState.IDLE)

    def test_preselection_tag_then_selection_does_not_write(self):
        self.w.select("CHECK_IN")
        self.c.handle_frame(self.frame())
        self.session.submit.assert_not_called()
        self.assertEqual(self.w.selection.state,ButtonState.IDLE)

    def test_expired_selection_no_write(self):
        self.w.select("CHECK_IN")
        self.w.clock.return_value=110.0
        self.c.handle_frame(self.frame(self.w.intent_token))
        self.session.submit.assert_not_called()
        self.assertEqual(self.w.selection.state,ButtonState.IDLE)

    def test_error_blocks_input_no_acknowledgement(self):
        f=self.submit()
        f.set_exception(sqlite3.OperationalError("fixture"))
        self.c._poll()
        self.assertTrue(self.w.blocked)
        self.session.acknowledge.assert_not_called()
        self.assertFalse(any("출근 완료" in x[0] for x in self.w.logs))
        self.c.handle_frame(self.frame())
        self.session.submit.assert_called_once()

    def test_post_commit_failure_shows_known_result_and_blocks(self):
        f=self.submit()
        f.set_exception(PostCommitStateError(AttendanceResult("x","CHECK_IN",T,employee_name="Test")))
        self.c._poll()
        self.assertTrue(self.w.blocked)
        self.assertTrue(any("출근 완료" in x[0] for x in self.w.logs))
        self.session.acknowledge.assert_not_called()

    def test_close_while_pending_refused(self):
        f=self.submit()
        self.c.close()
        self.assertFalse(self.w.closed)
        f.set_result(AttendanceResult("x","CHECK_IN",T))
        self.c.close()
        self.assertTrue(self.w.closed)

    def test_shutdown_refuses_new_cards_and_finishes_current_request(self):
        f=self.submit()
        self.c.request_shutdown()
        self.assertTrue(self.c.shutting_down)
        self.assertFalse(self.w.closed)
        self.c.handle_frame(self.frame(self.w.intent_token))
        self.session.submit.assert_called_once()
        f.set_result(AttendanceResult("x","CHECK_IN",T))
        self.c.request_shutdown()
        self.assertTrue(self.w.closed)
        self.session.acknowledge.assert_called_once_with(f)

    def test_test_source_forwarded(self):
        self.session.input_source="MANUAL_TEST"
        f=self.submit()
        self.parser.assert_called_once_with(UID,input_source="MANUAL_TEST")
        f.set_result(AttendanceResult("x","REVIEW",T,"MANUAL_TEST_ONLY"))
        self.c._poll()
        self.assertIn("근무 기록 저장 없음",self.w.logs[-1][0])


class DatabaseIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="rfid-gui-")
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.db=self.path/"isolated.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((ROOT/"app/database/schema_v1.sql").read_text(encoding="utf-8"))
            conn.executescript("""
            INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test');
            INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Test');
            INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES('a','a','TEST','Test');
            INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E','Test Employee','2020-01-01');
            INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES('c','b','0001234567','001');
            INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,'a');
            """)
        self.cfgpath=self.path/"cli_config.json"
        self.cfgdict={"db_path":"isolated.db","branch_code":"BR","device_code":"DEV","mode":"HID","no_sound":True}
        self.config=self.configuration()
        self.journal=CrashJournal(self.config.journal)
        self.offset=0
        self.clockpatch=patch("app.services.attendance_service.ClockMonitor",side_effect=lambda:ClockMonitor(T,100.0))
        self.clockpatch.start()
        self.addCleanup(self.clockpatch.stop)

    def configuration(self,**kw):
        self.cfgpath.write_text(json.dumps(dict(self.cfgdict,**kw)),encoding="utf-8")
        return load_config(self.cfgpath)

    def count(self,table):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def query(self,sql):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def parse(self,raw,*,input_source):
        with patch("app.infrastructure.rfid_reader.capture_clock",return_value=(T+self.offset,100.0+self.offset)):
            return parse_rfid_input(raw,input_source=input_source)

    def controller(self,session):
        w=FakeWindow()
        return w, AttendanceController(w,session,parser=self.parse,input_factory=Mock())

    def send(self,w,c,action=None,raw=UID,offset=0):
        self.offset=offset
        if action: w.select(action)
        c.handle_frame(CardFrame(raw,w.intent_token))
        if c.future is not None:
            c.future.result(timeout=10)
            c._poll()

    def test_real_db_gui_cycle_and_retag_no_record(self):
        with open_session(self.config) as session:
            w,c=self.controller(session)
            self.send(w,c)
            self.assertEqual(self.count("attendance_events"),0)
            self.send(w,c,"CHECK_IN")
            self.send(w,c,"CHECK_OUT",offset=3600)  # crosses midnight
            self.send(w,c,offset=3605)              # unintended retag
            self.assertEqual(self.count("attendance_events"),2)
            self.assertEqual(self.query("SELECT status,check_in_at,check_out_at,work_date FROM attendance_records"),
                             [("COMPLETED",T,T+3600,"2026-12-19")])
            self.assertEqual(w.selection.state,ButtonState.IDLE)
            self.assertEqual(self.journal.read(),"IDLE")
        self.assertEqual(self.journal.read(),"CLEAN")

    def test_win32_numlock_event_stream_through_real_service_and_sqlite(self):
        # Physical Tk events are simulated exactly as reported by the user.
        # Real adapter, controller, worker, Service, temporary DB.
        with open_session(self.config) as session:
            w=FakeWindow()
            w.root.tk.call.return_value="win32"
            w.root.bindtags.return_value=(".", "Tk", "all")
            w.root.winfo_children.return_value=[]
            c=AttendanceController(w,session,parser=self.parse)
            self.addCleanup(c.input.close)

            def tag(action=None,offset=0):
                self.offset=offset
                if action:
                    w.select(action)
                for digit in UID:
                    self.assertEqual(c.input._key(SimpleNamespace(
                        char=digit,keysym=digit,state=0x8)),"break")
                self.assertEqual(c.input._key(SimpleNamespace(
                    char="\r",keysym="Return",state=0x8)),"break")
                if c.future is not None:
                    c.future.result(timeout=10)
                    c._poll()

            tag()
            self.assertIn("버튼을 눌러주세요.",w.logs[-1][0])
            self.assertEqual(self.count("attendance_events"),0)
            tag("CHECK_IN")
            self.assertIn("출근 완료",w.logs[-1][0])
            tag("CHECK_OUT",offset=3600)
            self.assertIn("퇴근 완료",w.logs[-1][0])
            tag(offset=3605)
            self.assertIn("버튼을 눌러주세요.",w.logs[-1][0])
            self.assertEqual(self.count("attendance_events"),2)
            self.assertEqual(self.query("SELECT status,check_in_at,check_out_at FROM attendance_records"),
                             [("COMPLETED",T,T+3600)])
            self.assertEqual(w.selection.state,ButtonState.IDLE)
            c.close()

    def test_explicit_wrong_direction_unknown_and_invalid(self):
        with open_session(self.config) as session:
            w,c=self.controller(session)
            self.send(w,c,"CHECK_OUT")
            self.send(w,c,"CHECK_IN",raw="9999",offset=4)
            self.send(w,c,"CHECK_IN",raw="not a uid",offset=8)
            self.send(w,c,"CHECK_IN",offset=12)
            self.send(w,c,"CHECK_IN",offset=16)
            self.assertEqual(self.query("SELECT outcome,reason FROM attendance_events ORDER BY rowid"),
                [("REVIEW","NO_OPEN_SESSION"),("UNREGISTERED","CARD_NOT_FOUND"),
                 ("INVALID","INVALID_UID_FORMAT"),("CHECK_IN",None),("REVIEW","ALREADY_CHECKED_IN")])
            self.assertEqual(self.count("attendance_records"),1)

    def test_manual_test_event_but_no_actual_attendance_record(self):
        cfg=self.configuration(mode="TEST")
        with open_session(cfg) as session:
            w,c=self.controller(session)
            self.send(w,c,"CHECK_IN")
            self.assertEqual(self.query("SELECT input_source,outcome,reason FROM attendance_events"),
                             [("MANUAL_TEST","REVIEW","MANUAL_TEST_ONLY")])
            self.assertEqual(self.count("attendance_records"),0)

    def test_locks_shared_with_cli(self):
        with instance_lock(self.config.db_lock):
            with self.assertRaises(AlreadyRunning):
                with open_session(self.config): self.fail()
        with open_session(self.config):
            with self.assertRaises(AlreadyRunning):
                with instance_lock(self.config.runtime_lock): self.fail()

    def test_inflight_journal_blocks_startup_without_reset(self):
        self.journal.write("IN_FLIGHT")
        with self.assertRaisesRegex(DeploymentError,"RECOVERY_REQUIRED"):
            with open_session(self.config): self.fail()
        self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_worker_not_acknowledged_leaves_inflight_and_blocks_restart(self):
        with open_session(self.config) as session:
            scan=self.parse(UID,input_source="HID")
            f=session.submit(scan,action="CHECK_IN")
            self.assertEqual(f.result(timeout=10).outcome,"CHECK_IN")
            self.assertEqual(self.journal.read(),"IN_FLIGHT")
            with self.assertRaises(RuntimeError): session.submit(scan,action="CHECK_IN")
        self.assertEqual(self.count("attendance_records"),1)
        self.assertEqual(self.journal.read(),"IN_FLIGHT")
        with self.assertRaises(DeploymentError):
            with open_session(self.config): self.fail()

    def test_worker_error_retains_journal_and_no_success(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TRIGGER fail_gui BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'test'); END")
            conn.commit()
        with open_session(self.config) as session:
            w,c=self.controller(session)
            w.select("CHECK_IN")
            c.handle_frame(CardFrame(UID,w.intent_token))
            with self.assertRaises(sqlite3.IntegrityError):
                c.future.result(timeout=10)
            c._poll()
            self.assertTrue(w.blocked)
            self.assertEqual(self.count("attendance_records"),0)
            self.assertEqual(self.count("attendance_events"),0)
            self.assertEqual(self.journal.read(),"IN_FLIGHT")

    def test_reject_auto_or_wrong_source(self):
        with open_session(self.config) as session:
            scan=self.parse(UID,input_source="HID")
            with self.assertRaises(ValueError): session.submit(scan,action="AUTO")
            with self.assertRaises(ValueError): session.submit(self.parse(UID,input_source="MANUAL_TEST"), action="CHECK_IN")
            self.assertEqual(self.count("attendance_events"),0)

    def test_live_entry_uses_config_without_creating_db_on_error(self):
        root=MagicMock()
        args=SimpleNamespace(config=str(self.path/"missing.json"),no_sound=False)
        with redirect_stderr(io.StringIO()) as error:
            self.assertEqual(attendance_gui.run_live(root,args),11)
        self.assertIn("STARTUP_ERROR",error.getvalue())
        self.assertFalse((self.path/"missing.json").exists())


class RealHIDTests(unittest.TestCase):
    def setUp(self):
        try: self.root=tk.Tk()
        except tk.TclError: self.skipTest("No usable graphical display")
        self.addCleanup(self.root.destroy)

    def test_real_bindtags_enter_and_focus(self):
        from app.employee_gui.main_window import EmployeeAttendanceWindow
        win=EmployeeAttendanceWindow(self.root,sound=False,preview=False)
        received=[]
        adapter=HIDInput(self.root,intent=lambda:win.intent_token,on_frame=received.append,
                         focus_widget=win.rfid_focus,on_status=win.set_rfid_status)
        self.addCleanup(adapter.close)
        self.root.update()
        self.root.focus_force()  # test only: product never steals OS focus
        win.select("CHECK_IN")
        adapter.focus()
        self.root.update()
        self.assertIs(self.root.focus_get(), win.rfid_focus)
        # Synthetic keystrokes only; real USB reader check remains manual.
        for c in UID:
            win.rfid_focus.event_generate("<KeyPress>",keysym=c)
        win.rfid_focus.event_generate("<KeyPress>",keysym="Return")
        self.root.update()
        self.assertEqual([f.raw_uid for f in received],[UID])
        self.assertIsNotNone(received[0].intent)


if __name__=="__main__": unittest.main()
