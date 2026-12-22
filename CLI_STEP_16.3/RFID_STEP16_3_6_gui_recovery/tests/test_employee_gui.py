"""STEP 16.3.2 tests: headless log/entry tests plus real Tk layout on a display."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
from pathlib import Path
import subprocess
import sys
import tkinter as tk
import unittest
from unittest.mock import MagicMock, Mock, patch

import attendance_gui
from app.employee_gui.log_buffer import LogBuffer, LOG_LEVELS, make_entry
from app.employee_gui.main_window import EmployeeAttendanceWindow, PREVIEW_STATUS, PREVIEW_START
from app.employee_gui.button_state import ButtonState
from app.employee_gui.click_feedback import ClickFeedback

ROOT = Path(__file__).resolve().parents[1]
T = int(datetime(2026, 12, 19, 14, 50, tzinfo=timezone.utc).timestamp())


class ScreenLogTests(unittest.TestCase):
    def test_timestamp_and_korean_text(self):
        entry = make_entry("김민수 | 출근 완료", level="check_in", timestamp=T)
        self.assertEqual(entry.line, "[2026-12-19 23:50:00]  김민수 | 출근 완료")
        self.assertEqual(entry.level, "check_in")

    def test_clock_crosses_kst_midnight(self):
        self.assertEqual(make_entry("테스트", timestamp=T+600).stamp, "2026-12-20 00:00:00")

    def test_default_timestamp_uses_current_clock(self):
        with patch("app.employee_gui.log_buffer.time.time", return_value=T+0.9):
            self.assertEqual(make_entry("테스트").stamp, "2026-12-19 23:50:00")

    def test_control_chars_are_literal_single_line(self):
        entry = make_entry("a\nb\rc\t\x1b[31md\x00", timestamp=T)
        self.assertEqual(entry.message, "a?b?c??[31md?")
        self.assertEqual(len(entry.line.splitlines()), 1)

    def test_all_log_levels(self):
        for level in LOG_LEVELS:
            with self.subTest(level=level):
                self.assertEqual(make_entry("test", level=level, timestamp=T).level, level)

    def test_invalid_values(self):
        bad = [
            {"message": ""},
            {"message": "  "},
            {"message": 123},
            {"message": "test", "level": "success"},
            {"message": "test", "level": []},
            {"message": "test", "timestamp": True},
            {"message": "test", "timestamp": 1.5},
        ]
        for opts in bad:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                make_entry(**opts)

    def test_chronological_bounded_buffer(self):
        buf = LogBuffer(3)
        for i in range(5):
            entry, evicted = buf.append(str(i), timestamp=T+i)
            self.assertEqual(entry.message, str(i))
            self.assertEqual(evicted, i>=3)
        self.assertEqual([e.message for e in buf.entries], ["2","3","4"])

    def test_default_buffer_count_is_200(self):
        buf = LogBuffer()
        for i in range(215):
            buf.append(str(i), timestamp=T+i)
        self.assertEqual(len(buf.entries), 200)
        self.assertEqual(buf.entries[0].message, "15")

    def test_invalid_append_does_not_evict_good_entries(self):
        buf = LogBuffer(1)
        buf.append("original", timestamp=T)
        with self.assertRaises(ValueError):
            buf.append("", timestamp=T)
        self.assertEqual(buf.entries[0].message, "original")

    def test_invalid_max_entries(self):
        for value in (0, -1, True, 1.5, "200"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                LogBuffer(value)


class EntryTests(unittest.TestCase):
    def test_help_does_not_initialize_tk(self):
        with patch("tkinter.Tk") as factory, redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as err:
                attendance_gui.main(["--help"])
            self.assertEqual(err.exception.code, 0)
        factory.assert_not_called()
        self.assertIn("DB/RFID 미연동", out.getvalue())

    def test_unknown_arguments_rejected_before_tk(self):
        with patch("tkinter.Tk") as factory, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as err:
                attendance_gui.main(["--db", "attendance.db"])
            self.assertEqual(err.exception.code, 2)
        factory.assert_not_called()

    def test_entrypoint_constructs_window_and_runs_event_loop(self):
        root = MagicMock()
        root.winfo_exists.return_value = 1
        with patch("tkinter.Tk", return_value=root) as factory, \
             patch("app.employee_gui.main_window.EmployeeAttendanceWindow") as window:
            self.assertEqual(attendance_gui.main(["--preview"]), 0)
        factory.assert_called_once_with()
        window.assert_called_once_with(root, sound=True)
        root.mainloop.assert_called_once_with()
        root.destroy.assert_called_once_with()

    def test_hid_diagnostic_does_not_run_live_db(self):
        root=MagicMock()
        root.winfo_exists.return_value=1
        with patch("tkinter.Tk",return_value=root), patch("attendance_gui.run_live") as live, \
             patch("attendance_gui.run_hid_diagnostic",return_value=0) as diagnostic:
            self.assertEqual(attendance_gui.main(["--diagnose-hid"]),0)
        live.assert_not_called()
        diagnostic.assert_called_once()

    def test_no_sound_flag_forwarded(self):
        root = MagicMock()
        root.winfo_exists.return_value = 1
        with patch("tkinter.Tk", return_value=root), patch("app.employee_gui.main_window.EmployeeAttendanceWindow") as window:
            self.assertEqual(attendance_gui.main(["--preview", "--no-sound"]), 0)
        window.assert_called_once_with(root, sound=False)

    def test_no_display_reports_error_without_constructing_window(self):
        with patch("tkinter.Tk", side_effect=tk.TclError("no display")), \
             patch("app.employee_gui.main_window.EmployeeAttendanceWindow") as window, \
             redirect_stderr(io.StringIO()) as out:
            self.assertEqual(attendance_gui.main(["--preview"]), 1)
        window.assert_not_called()
        self.assertIn("Cannot open a graphical display",out.getvalue())

    def test_cleanup_on_event_loop_exception(self):
        root = MagicMock()
        root.winfo_exists.return_value = 1
        root.mainloop.side_effect = RuntimeError("fixture")
        with patch("tkinter.Tk", return_value=root), \
             patch("app.employee_gui.main_window.EmployeeAttendanceWindow"), \
             self.assertRaises(RuntimeError):
            attendance_gui.main(["--preview"])
        root.destroy.assert_called_once_with()

    def test_gui_import_does_not_import_db_or_attendance_service(self):
        code = """
import sys
import attendance_gui
assert 'tkinter' not in sys.modules
from app.employee_gui.main_window import EmployeeAttendanceWindow
assert 'app.database.connection' not in sys.modules
assert 'app.services.attendance_service' not in sys.modules
assert 'app.infrastructure.rfid_reader' not in sys.modules
"""
        process = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                                 capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stdout+process.stderr)


class HeadlessWindowTests(unittest.TestCase):
    """Mock only the native widget objects, while running actual window logic."""

    def fixture(self, on_action=None, **kwargs):
        root = MagicMock()
        root.tk.call.return_value = 1.25
        with patch("app.employee_gui.main_window.tk.Frame", return_value=MagicMock()) as frame, \
             patch("app.employee_gui.main_window.RoundedButton", side_effect=[MagicMock(),MagicMock()]) as button, \
             patch("app.employee_gui.main_window.tk.Label",return_value=MagicMock()), \
             patch("app.employee_gui.main_window.tk.StringVar",return_value=MagicMock()) as status, \
             patch("app.employee_gui.main_window.tkfont.nametofont") as default_font, \
             patch("app.employee_gui.main_window.tkfont.Font",side_effect=[MagicMock(),MagicMock(),MagicMock()]), \
             patch("app.employee_gui.main_window.LogView",return_value=MagicMock()) as log:
            default_font.return_value.actual.return_value = "Example Font"
            window = EmployeeAttendanceWindow(root, on_action=on_action, max_log_entries=7, sound=False, **kwargs)
        return window, root, frame, button, status, log

    def test_layout_configures_equal_columns_resizable_rows_and_minimum(self):
        w, root, frame, _, _, log = self.fixture()
        root.minsize.assert_called_once_with(640,420)
        root.geometry.assert_called_once_with("900x600")
        root.grid_columnconfigure.assert_called_once_with(0,weight=1)
        root.grid_rowconfigure.assert_any_call(0,weight=2,minsize=124)
        root.grid_rowconfigure.assert_any_call(1,weight=3,minsize=158)
        columns = frame.return_value.grid_columnconfigure
        columns.assert_any_call(0,weight=1,uniform="actions")
        columns.assert_any_call(1,weight=1,uniform="actions")
        self.assertEqual(w.check_in_button.grid.call_args.kwargs["sticky"],"nsew")
        self.assertEqual(w.check_out_button.grid.call_args.kwargs["sticky"],"nsew")
        self.assertEqual(w.log_view.grid.call_args.kwargs["sticky"],"nsew")
        log.assert_called_once_with(root,max_entries=7)

    def test_buttons_emit_exact_explicit_actions(self):
        selected = Mock()
        w, _, _, make_button, _, _ = self.fixture(on_action=selected)
        first,second = [call.kwargs for call in make_button.call_args_list]
        self.assertEqual((first["label"],second["label"]),("출근","퇴근"))
        first["command"]()
        second["command"]()
        self.assertEqual([x.args for x in selected.call_args_list],[("CHECK_IN",),("CHECK_OUT",)])

    def test_default_buttons_only_show_preview_messages(self):
        w, _, _, make_button, status, log = self.fixture()
        for call in make_button.call_args_list:
            call.kwargs["command"]()
        messages = [call.args[0] for call in log.return_value.append.call_args_list]
        self.assertEqual(messages, [PREVIEW_START,
            "출근 버튼 선택 · 카드 태그 대기 (화면 테스트)",
            "퇴근 버튼 선택 · 카드 태그 대기 (화면 테스트)"])
        self.assertTrue(all("출근 완료" not in m and "퇴근 완료" not in m for m in messages))
        self.assertEqual(status.call_args.kwargs["value"], PREVIEW_STATUS)

    def test_status_and_log_public_methods(self):
        w, _, _, _, status, log = self.fixture()
        w.set_status("DB / RFID 미연동")
        status.return_value.set.assert_called_with("DB / RFID 미연동")
        w.append_log("메시지",level="warning",timestamp=T)
        log.return_value.append.assert_called_with("메시지",level="warning",timestamp=T)

    def test_resize_font_is_clamped_and_no_unnecessary_write(self):
        w, *_ = self.fixture()
        font = w.button_font
        w.hint_font.metrics.return_value = 20
        font.cget.return_value = 18
        w._resize_button_font(Mock(width=50,height=20))
        font.configure.assert_not_called()
        w._resize_button_font(Mock(width=3000,height=2000))
        font.configure.assert_called_once_with(size=64)
        font.configure.reset_mock()
        w._resize_button_font(Mock(width=900,height=200))
        font.configure.assert_called_once_with(size=60)

    def test_toggle_switch_cancel_and_sound_only_accepted_clicks(self):
        feedback = Mock()
        w, *_ = self.fixture(feedback=feedback)
        self.assertEqual(w.state,ButtonState.IDLE)
        self.assertEqual(w.select("CHECK_IN"),"SELECTED")
        w.check_in_button.set_visual.assert_called_with(selected=True,enabled=True,processing=False)
        self.assertEqual(w.select("CHECK_OUT"),"SELECTED")
        self.assertEqual(w.state,ButtonState.CHECK_OUT_SELECTED)
        w.check_in_button.set_visual.assert_called_with(selected=False,enabled=True,processing=False)
        self.assertEqual(w.select("CHECK_OUT"),"CANCELLED")
        self.assertEqual(w.state,ButtonState.IDLE)
        self.assertEqual(feedback.request.call_count,3)

    def test_processing_consumes_selection_disables_buttons_and_returns_idle(self):
        feedback = Mock()
        w, *_ = self.fixture(feedback=feedback)
        self.assertIsNone(w.begin_processing())
        w.select("CHECK_IN")
        req=w.begin_processing()
        self.assertEqual(req.action,"CHECK_IN")
        self.assertEqual(w.state,ButtonState.PROCESSING)
        w.check_in_button.set_visual.assert_called_with(selected=True,enabled=False,processing=True)
        w.check_out_button.set_visual.assert_called_with(selected=False,enabled=False,processing=False)
        self.assertIsNone(w.begin_processing())
        self.assertEqual(w.select("CHECK_OUT"),"BLOCKED")
        self.assertFalse(w.cancel_selection())
        self.assertEqual(feedback.request.call_count,1)
        self.assertTrue(w.finish_processing(req))
        self.assertEqual(w.state,ButtonState.IDLE)
        w.check_in_button.set_visual.assert_called_with(selected=False,enabled=True,processing=False)
        self.assertFalse(w.finish_processing(req))

    def test_timeout_uses_monotonic_and_stale_timer_is_ignored(self):
        clock=Mock(return_value=100.0)
        feedback=Mock()
        w, root, *_=self.fixture(monotonic=clock,feedback=feedback)
        w.select("CHECK_IN")
        first=w._timer_generation
        self.assertTrue(any(c.args[0]==10000 for c in root.after.call_args_list))
        clock.return_value=104
        w.select("CHECK_OUT")
        generation=w._timer_generation
        clock.return_value=110
        w._on_timeout(first)
        self.assertEqual(w.state,ButtonState.CHECK_OUT_SELECTED)
        w._on_timeout(generation)  # early timer re-schedules remaining 4s
        self.assertEqual(w.state,ButtonState.CHECK_OUT_SELECTED)
        clock.return_value=114
        w._on_timeout(w._timer_generation)
        self.assertEqual(w.state,ButtonState.IDLE)
        self.assertEqual(feedback.request.call_count,2)

    def test_expired_selection_cannot_be_consumed_even_before_timer_callback(self):
        clock=Mock(return_value=100.0)
        w, *_=self.fixture(monotonic=clock)
        w.select("CHECK_IN")
        clock.return_value=110.0
        self.assertIsNone(w.begin_processing())
        self.assertEqual(w.state,ButtonState.IDLE)

    def test_child_focus_change_does_not_cancel_but_window_loss_does(self):
        feedback=Mock()
        w, root, *_=self.fixture(feedback=feedback)
        w.select("CHECK_OUT")
        child=Mock()
        child.winfo_toplevel.return_value=root
        root.focus_displayof.return_value=child
        w._check_window_focus()
        self.assertEqual(w.state,ButtonState.CHECK_OUT_SELECTED)
        root.focus_displayof.return_value=None
        w._check_window_focus()
        self.assertEqual(w.state,ButtonState.IDLE)
        self.assertEqual(feedback.request.call_count,1)

    def test_unmap_only_main_window_and_not_processing(self):
        w, root, *_=self.fixture()
        w.select("CHECK_IN")
        w._unmapped(Mock(widget=Mock()))
        self.assertEqual(w.state,ButtonState.CHECK_IN_SELECTED)
        w._unmapped(Mock(widget=root))
        self.assertEqual(w.state,ButtonState.IDLE)
        w.select("CHECK_OUT")
        req=w.begin_processing()
        root.focus_displayof.return_value=None
        w._check_window_focus()
        w._unmapped(Mock(widget=root))
        self.assertEqual(w.state,ButtonState.PROCESSING)
        self.assertTrue(w.finish_processing(req))

    def test_feedback_failure_only_warns_and_keeps_selection(self):
        feedback=Mock()
        feedback.take_warning.side_effect=[True,False,False,False]
        feedback.busy=False
        w, _, _, _, _, log=self.fixture(feedback=feedback)
        w.select("CHECK_IN")
        w._poll_audio()
        w._poll_audio()
        messages=[c.args[0] for c in log.return_value.append.call_args_list]
        self.assertEqual(sum("비프음을 재생할 수 없습니다" in m for m in messages),1)
        self.assertEqual(w.state,ButtonState.CHECK_IN_SELECTED)

    def test_close_cancels_jobs_and_disables_new_intents(self):
        feedback=Mock()
        w,root,*_=self.fixture(feedback=feedback)
        w.select("CHECK_IN")
        w._focus_out(Mock())
        w.close()
        feedback.close.assert_called_once_with()
        root.destroy.assert_called_once_with()
        self.assertTrue(root.after_cancel.called)
        self.assertEqual(w.select("CHECK_OUT"),"BLOCKED")
        self.assertIsNone(w.begin_processing())

    def test_callback_error_cancels_selection_without_success(self):
        notify=Mock(side_effect=RuntimeError("fixture"))
        w, _, _, _, _, log=self.fixture(on_action=notify)
        w.select("CHECK_IN")
        self.assertEqual(w.state,ButtonState.IDLE)
        self.assertIn("오류",log.return_value.append.call_args.args[0])



class RealTkWindowTests(unittest.TestCase):
    """Actual widgets, not mocks. Skips when there is no usable graphical display."""

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"No usable graphical display ({type(exc).__name__})")
        self.addCleanup(self.destroy)

    def destroy(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def window(self, **kwargs):
        w = EmployeeAttendanceWindow(self.root, sound=False, **kwargs)
        self.root.update_idletasks()
        self.root.update()
        return w

    def test_real_window_title_labels_preview_status(self):
        w = self.window()
        self.assertEqual(self.root.title(), "RFID 출퇴근 관리")
        self.assertEqual((w.check_in_button.label,w.check_out_button.label),("출근","퇴근"))
        self.assertIn(PREVIEW_STATUS,w.status_var.get())
        self.assertEqual(str(w.log_view.text.cget("state")),"disabled")
        self.assertIn(PREVIEW_START,w.log_view.text.get("1.0","end"))

    def test_real_invocation_emits_intent_callbacks(self):
        seen=[]
        w=self.window(on_action=seen.append)
        w.check_in_button.invoke()
        w.check_out_button.invoke()
        self.assertEqual(seen,["CHECK_IN","CHECK_OUT"])

    def test_preview_clicks_do_not_show_success(self):
        w=self.window()
        w.check_in_button.invoke()
        w.check_out_button.invoke()
        content=w.log_view.text.get("1.0","end")
        self.assertIn("출근 버튼 선택",content)
        self.assertIn("퇴근 버튼 선택",content)
        self.assertNotIn("출근 완료",content)
        self.assertNotIn("퇴근 완료",content)

    def test_log_cap_and_widget_content_match_buffer(self):
        w=self.window(max_log_entries=3)
        for i in range(10):
            w.append_log(f"event {i}",level="warning",timestamp=T+i)
        content=w.log_view.text.get("1.0","end-1c").splitlines()
        self.assertEqual(content,[e.line for e in w.log_view.buffer.entries])
        self.assertEqual(len(content),3)
        self.assertIn("event 7",content[0])
        self.assertIn("event 9",content[-1])
        self.assertEqual(str(w.log_view.text.cget("state")),"disabled")

    def test_log_has_separate_color_tags_and_timestamp(self):
        w=self.window()
        w.append_log("출근 예시",level="check_in",timestamp=T)
        w.append_log("퇴근 예시",level="check_out",timestamp=T)
        w.append_log("검토 필요",level="warning",timestamp=T)
        for tag in ("timestamp","check_in","check_out","warning"):
            self.assertTrue(w.log_view.text.tag_ranges(tag))
        self.assertNotEqual(w.log_view.text.tag_cget("check_in","foreground"),
                            w.log_view.text.tag_cget("check_out","foreground"))

    def test_resize_buttons_equal_and_regions_grow(self):
        w=self.window()
        sizes=[]
        for geometry in ("640x420","1000x700"):
            self.root.geometry(geometry)
            self.root.update_idletasks()
            self.root.update()
            self.assertTrue(w.check_in_button.winfo_ismapped())
            self.assertTrue(w.check_out_button.winfo_ismapped())
            self.assertLessEqual(abs(w.check_in_button.winfo_width()-w.check_out_button.winfo_width()),1)
            self.assertGreater(w.check_in_button.winfo_height(),60)
            self.assertGreater(w.log_view.winfo_height(),80)
            self.assertLessEqual(w.log_view.winfo_y()+w.log_view.winfo_height(),w.status_label.winfo_y())
            sizes.append((w.check_in_button.winfo_width(), w.check_in_button.winfo_height(),
                          w.log_view.winfo_width(),w.log_view.winfo_height()))
        self.assertTrue(all(b>a for a,b in zip(sizes[0],sizes[1])),sizes)

    def test_real_rounded_buttons_toggle_and_render_hint(self):
        w=self.window()
        w.check_in_button.invoke()
        self.root.update_idletasks()
        self.assertTrue(w.check_in_button.selected)
        self.assertFalse(w.check_out_button.selected)
        self.assertTrue(w.check_in_button.find_withtag("hint"))
        w.check_out_button.invoke()
        self.assertFalse(w.check_in_button.selected)
        self.assertTrue(w.check_out_button.selected)
        w.check_out_button.invoke()
        self.assertEqual(w.state,ButtonState.IDLE)
        self.assertFalse(w.check_out_button.selected)

    def test_real_processing_blocks_button_invoke(self):
        w=self.window()
        w.check_in_button.invoke()
        req=w.begin_processing()
        self.assertFalse(w.check_in_button.enabled)
        self.assertFalse(w.check_out_button.enabled)
        self.assertTrue(w.check_in_button.processing)
        w.check_out_button.invoke()
        self.assertEqual(w.state,ButtonState.PROCESSING)
        self.assertTrue(w.finish_processing(req))
        self.assertTrue(w.check_in_button.enabled)
        self.assertTrue(w.check_out_button.enabled)

    def test_real_selected_text_fits_in_minimum_window(self):
        w=self.window()
        self.root.geometry("640x420")
        self.root.update()
        w.check_in_button.invoke()
        self.root.update_idletasks()
        b=w.check_in_button
        for tag in ("title","hint"):
            x0,y0,x1,y1=b.bbox(tag)
            self.assertGreaterEqual(x0,0)
            self.assertGreaterEqual(y0,0)
            self.assertLessEqual(x1,b.winfo_width())
            self.assertLessEqual(y1,b.winfo_height())


    def test_real_log_scrolls_to_newest(self):
        w=self.window()
        self.root.geometry("640x420")
        for i in range(100):
            w.append_log(f"test {i}", timestamp=T+i)
        self.root.update_idletasks()
        self.root.update()
        # Test the actual user-visible last log line, not Windows Tk's
        # approximate yview fractions. Flush geometry before checking.
        text = w.log_view.text
        last = text.index("end-2c linestart")
        self.assertIn("test 99", text.get(last, "end-1c"))
        self.assertIsNotNone(text.dlineinfo(last), "Latest log line is not visible")


if __name__ == "__main__":
    unittest.main()
