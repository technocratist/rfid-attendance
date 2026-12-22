"""STEP 16.3.3 isolated state, interaction, nonblocking sound tests."""
import threading
import time
import unittest
from unittest.mock import Mock

from app.employee_gui.button_state import ButtonState, ProcessingRequest, SelectionState
from app.employee_gui.click_feedback import ClickFeedback, CLICK_FREQUENCY, CLICK_DURATION_MS
from app.employee_gui.rounded_button import RoundedButton, rounded_points, CHECK_IN_PALETTE
from app.infrastructure.sound_player import PATTERNS


class StateTests(unittest.TestCase):
    def setUp(self):
        self.clock=Mock(return_value=100.0)
        self.s=SelectionState(monotonic=self.clock)

    def test_initial_idle_and_no_selection_cannot_process(self):
        self.assertEqual(self.s.state,ButtonState.IDLE)
        self.assertIsNone(self.s.selected_action)
        self.assertIsNone(self.s.begin_processing())
        self.assertIsNone(self.s.remaining())

    def test_same_selection_cancels(self):
        self.assertEqual(self.s.click("CHECK_IN"),"SELECTED")
        self.assertEqual(self.s.state,ButtonState.CHECK_IN_SELECTED)
        self.assertEqual(self.s.remaining(),10.0)
        self.assertEqual(self.s.click("CHECK_IN"),"CANCELLED")
        self.assertEqual(self.s.state,ButtonState.IDLE)
        self.assertIsNone(self.s.remaining())

    def test_other_action_replaces_and_restarts_timeout(self):
        self.s.click("CHECK_IN")
        self.clock.return_value=106.0
        self.s.click("CHECK_OUT")
        self.assertEqual(self.s.selected_action,"CHECK_OUT")
        self.assertEqual(self.s.deadline,116.0)
        self.clock.return_value=110
        self.assertFalse(self.s.expire())
        self.clock.return_value=116
        self.assertTrue(self.s.expire())
        self.assertIsNone(self.s.selected_action)

    def test_exact_expiry_before_consume(self):
        self.s.click("CHECK_OUT")
        self.clock.return_value=110
        self.assertIsNone(self.s.begin_processing())
        self.assertEqual(self.s.state,ButtonState.IDLE)

    def test_click_after_expiry_is_fresh_selection(self):
        self.s.click("CHECK_IN")
        self.clock.return_value=110
        self.assertEqual(self.s.click("CHECK_IN"),"SELECTED")
        self.assertEqual(self.s.deadline,120)

    def test_one_shot_processing_and_no_timeout_while_busy(self):
        self.s.click("CHECK_OUT")
        req=self.s.begin_processing()
        self.assertEqual(req.action,"CHECK_OUT")
        self.assertIsNone(self.s.selected_action)
        self.assertIsNone(self.s.deadline)
        self.clock.return_value=200
        self.assertFalse(self.s.expire())
        self.assertFalse(self.s.cancel())
        self.assertIsNone(self.s.begin_processing())
        self.assertEqual(self.s.click("CHECK_IN"),"BLOCKED")
        self.assertTrue(self.s.finish_processing(req))
        self.assertEqual(self.s.state,ButtonState.IDLE)

    def test_stale_or_forged_completion_cannot_reset_newer_request(self):
        self.s.click("CHECK_IN")
        req1=self.s.begin_processing()
        self.assertTrue(self.s.finish_processing(req1))
        self.s.click("CHECK_OUT")
        req2=self.s.begin_processing()
        self.assertFalse(self.s.finish_processing(req1))
        self.assertFalse(self.s.finish_processing(ProcessingRequest(req2.action,req2.sequence)))
        self.assertEqual(self.s.state,ButtonState.PROCESSING)
        self.assertTrue(self.s.finish_processing(req2))

    def test_cancel_idempotent(self):
        self.assertFalse(self.s.cancel())
        self.s.click("CHECK_OUT")
        self.assertTrue(self.s.cancel())
        self.assertFalse(self.s.cancel())

    def test_invalid_click_does_not_arm(self):
        for val in (None,"AUTO","IDLE","",["CHECK_IN"],True):
            with self.subTest(val=val), self.assertRaises(ValueError):
                self.s.click(val)
            self.assertEqual(self.s.state,ButtonState.IDLE)

    def test_invalid_timeout_rejected(self):
        for val in (0,-1,float("inf"),float("nan"),True,"10"):
            with self.subTest(val=val), self.assertRaises(ValueError):
                SelectionState(timeout_seconds=val)

    def test_invalid_clock_fails_without_arming(self):
        self.clock.return_value=float("nan")
        with self.assertRaises(ValueError):
            self.s.click("CHECK_IN")
        self.assertEqual(self.s.state,ButtonState.IDLE)

    def test_restart_has_no_pending_action(self):
        self.s.click("CHECK_IN")
        fresh=SelectionState(monotonic=self.clock)
        self.assertEqual(fresh.state,ButtonState.IDLE)
        self.assertIsNone(fresh.begin_processing())


class InlineThread:
    """Deterministic stand-in for playing a tone on a spawned thread."""
    def __init__(self, *, target, **_):
        self.target=target

    def start(self):
        self.target()


class SoundTests(unittest.TestCase):
    def test_distinct_click_tone(self):
        beep=Mock()
        feedback=ClickFeedback(beep=beep,thread_factory=InlineThread)
        self.assertTrue(feedback.request())
        beep.assert_called_once_with(CLICK_FREQUENCY,CLICK_DURATION_MS)
        self.assertTrue(all(CLICK_FREQUENCY!=f for p in PATTERNS.values() for f,_ in p))
        self.assertFalse(feedback.busy)
        self.assertFalse(feedback.take_warning())

    def test_actual_thread_does_not_block_and_coalesces_rapid_clicks(self):
        entered=threading.Event()
        release=threading.Event()
        done=threading.Event()
        def beep(*_):
            entered.set()
            release.wait(5)
            done.set()
        feedback=ClickFeedback(beep=beep)
        self.addCleanup(feedback.close)
        self.addCleanup(release.set)
        self.assertTrue(feedback.request())
        self.assertTrue(entered.wait(1))
        self.assertFalse(done.is_set())
        self.assertTrue(feedback.busy)
        self.assertFalse(feedback.request())
        release.set()
        self.assertTrue(done.wait(1))
        deadline=time.monotonic()+1
        while feedback.busy and time.monotonic()<deadline:
            time.sleep(.005)
        self.assertFalse(feedback.busy)

    def test_audio_failure_warning_once_and_no_retries(self):
        for exc in (ImportError("winsound"),RuntimeError("audio"),OSError("device")):
            beep=Mock(side_effect=exc)
            feedback=ClickFeedback(beep=beep,thread_factory=InlineThread)
            self.assertTrue(feedback.request())
            self.assertFalse(feedback.busy)
            self.assertTrue(feedback.take_warning())
            self.assertFalse(feedback.take_warning())
            self.assertFalse(feedback.request())
            beep.assert_called_once()

    def test_thread_start_failure_does_not_escape(self):
        factory=Mock(side_effect=RuntimeError("thread"))
        feedback=ClickFeedback(thread_factory=factory)
        self.assertFalse(feedback.request())
        self.assertFalse(feedback.busy)
        self.assertTrue(feedback.take_warning())
        self.assertFalse(feedback.request())

    def test_no_sound_and_closed_do_not_spawn_worker(self):
        factory=Mock()
        feedback=ClickFeedback(enabled=False,thread_factory=factory)
        self.assertFalse(feedback.request())
        feedback=ClickFeedback(thread_factory=factory)
        feedback.close()
        self.assertFalse(feedback.request())
        factory.assert_not_called()


class RoundedButtonTests(unittest.TestCase):
    """Test interaction handlers without creating a Tcl display."""
    def button(self):
        b=RoundedButton.__new__(RoundedButton)
        b.enabled=True
        b.pressed=b.hover=b.focused=b._key_down=b.selected=b.processing=False
        b.command=Mock()
        b._redraw=Mock()
        b.focus_set=Mock()
        b.configure=Mock()
        b.winfo_width=Mock(return_value=200)
        b.winfo_height=Mock(return_value=100)
        return b

    def test_radius_clamp_within_box(self):
        pts=rounded_points(5,8,35,28,100)
        self.assertTrue(all(5<=x<=35 for x in pts[::2]))
        self.assertTrue(all(8<=y<=28 for y in pts[1::2]))

    def test_press_and_release_inside_invokes_once(self):
        b=self.button()
        b._press(Mock())
        self.assertTrue(b.pressed)
        b._release(Mock(x=40,y=40))
        self.assertFalse(b.pressed)
        b.command.assert_called_once_with()
        b._release(Mock(x=40,y=40))
        b.command.assert_called_once_with()

    def test_drag_outside_does_not_invoke(self):
        b=self.button()
        b._press(Mock())
        b._release(Mock(x=300,y=40))
        b.command.assert_not_called()

    def test_disabled_button_cannot_activate(self):
        b=self.button()
        b.set_visual(enabled=False)
        b._press(Mock())
        b._release(Mock(x=40,y=40))
        b._space_press(Mock())
        b._space_release(Mock())
        b.invoke()
        b.command.assert_not_called()

    def test_space_click_and_repeated_keypress(self):
        b=self.button()
        for _ in range(3):
            b._space_press(Mock())
        b._space_release(Mock())
        b._space_release(Mock())
        b.command.assert_called_once_with()

    def test_focus_loss_clears_pressed_state(self):
        b=self.button()
        b._space_press(Mock())
        b._focus_out(Mock())
        b._space_release(Mock())
        b.command.assert_not_called()
        self.assertFalse(b.pressed)


if __name__=="__main__":
    unittest.main()
