"""STEP 18.11 update: countdown is read-only, actual lock stays authoritative."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.models.auth import AuthUnavailable, InvalidPassword, LoginLocked, LOCK_SECONDS, MAX_FAILURES
from app.repositories.admin_repository import THROTTLE_KEY
from app.services.auth_service import AuthService
from app.services.login_lock_status import remaining_login_lock_seconds
from test_admin_roles_v2 import create_db
from test_admin_login import PASSWORD, WRONG, FrameStub, tk

if tk is not None:
    from app.gui.auth_controller import AuthController
    from app.gui.auth_views import LoginFrame


class LockFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rfid-lock-countdown-")
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "fixture.db"
        create_db(self.db, 2)
        self.now = 1800000000
        self.auth = self.service()
        self.auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)

    def service(self):
        return AuthService(self.db, "BR", now=lambda: self.now, require_role_schema=True)

    def remaining(self, db=None):
        return remaining_login_lock_seconds(db or self.db, now=lambda: self.now)

    def lock(self):
        for i in range(MAX_FAILURES):
            with self.assertRaises(LoginLocked if i == MAX_FAILURES - 1 else InvalidPassword):
                self.auth.login("owner", WRONG)

    def snapshot(self):
        with closing(get_connection(self.db, read_only=True)) as c:
            return (
                [tuple(r) for r in c.execute("SELECT value_json FROM app_settings WHERE setting_key=?", (THROTTLE_KEY,))],
                [tuple(r) for r in c.execute("SELECT * FROM audit_logs ORDER BY rowid")],
            )


class LockStatusTests(LockFixture):
    def test_countdown_exact_and_read_only_including_expiry(self):
        self.assertEqual(self.remaining(), 0)
        self.lock()
        before = self.snapshot()
        self.assertEqual(self.remaining(), 300)
        self.now += 1
        self.assertEqual(self.remaining(), 299)
        self.now += 1
        self.assertEqual(self.remaining(), 298)
        self.now += 297
        self.assertEqual(self.remaining(), 1)
        self.now += 1
        self.assertEqual(self.remaining(), 0)
        self.now += 50
        self.assertEqual(self.remaining(), 0)
        self.assertEqual(self.snapshot(), before)

    def test_restart_and_authoritative_login_gate(self):
        self.lock()
        self.now += 65
        self.assertEqual(self.remaining(), LOCK_SECONDS - 65)
        restarted = self.service()
        with self.assertRaises(LoginLocked) as cm:
            restarted.login("owner", PASSWORD)
        self.assertEqual(cm.exception.seconds, 235)
        self.now += 235
        self.assertEqual(self.remaining(), 0)
        self.assertEqual(restarted.login("owner", PASSWORD).username, "owner")

    def test_missing_or_corrupt_limiter_fails_closed(self):
        with self.assertRaises(AuthUnavailable):
            self.remaining(self.db.with_name("missing.db"))
        with closing(get_connection(self.db)) as c:
            c.execute("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",
                      (THROTTLE_KEY,'{"failures":5,"locked_until":0}'))
        with self.assertRaises(AuthUnavailable):
            self.remaining()


class CountdownFrameStub(FrameStub):
    def start_login_lock(self, seconds, reader, *, notice=""):
        self.ready = False
        self.seconds = seconds
        self.reader = reader
        self.notice = notice


@unittest.skipIf(tk is None, "Tkinter unavailable")
class ControllerTests(LockFixture):
    def setUp(self):
        super().setUp()
        self.root = Mock()
        self.root.winfo_children.return_value = []
        for target, obj in (
            ("LoginFrame", CountdownFrameStub),
            ("remaining_login_lock_seconds", self.remaining),
            ("AdminApplication", Mock()),
        ):
            context = patch("app.gui.auth_controller." + target, obj)
            context.start()
            self.addCleanup(context.stop)

    def test_fifth_failed_login_enters_countdown_and_blocks_submission(self):
        controller = AuthController(self.root, self.auth)
        frame = controller.login_frame
        for _ in range(MAX_FAILURES - 1):
            self.assertIn("올바르지", controller.submit_login("owner", WRONG))
            self.assertTrue(frame.ready)
        self.assertIn("300초", controller.submit_login("owner", WRONG))
        self.assertFalse(frame.ready)
        self.assertEqual(frame.seconds, 300)
        self.now += 1
        self.assertEqual(frame.reader(), 299)
        before = self.snapshot()
        with patch.object(self.auth, "login") as login:
            controller.submit_login("owner", PASSWORD)
            login.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(controller.app)

    def test_restart_recovers_remaining_countdown_without_auth_attempt(self):
        self.lock()
        self.now += 29
        before = self.snapshot()
        controller = AuthController(self.root, self.service())
        frame = controller.login_frame
        self.assertEqual(frame.seconds, 271)
        self.assertFalse(frame.ready)
        self.assertEqual(self.snapshot(), before)
        self.now += 271
        self.assertEqual(frame.reader(), 0)
        self.assertEqual(self.snapshot(), before)

    def test_unverified_readiness_at_expiry_cannot_unlock(self):
        self.lock()
        controller = AuthController(self.root, self.service())
        self.now += LOCK_SECONDS
        with patch.object(controller.auth, "check_ready", side_effect=AuthUnavailable("fixture")):
            with self.assertRaises(AuthUnavailable):
                controller.login_frame.reader()


@unittest.skipIf(tk is None, "Tkinter unavailable")
class ViewTests(unittest.TestCase):
    def setUp(self):
        self.form = Mock()
        self.form.ready = True
        self.form._lock_job = None
        self.form._lock_reader = None
        self.form._lock_notice = ""
        self.form._is_alive.return_value = True
        self.form.button.instate.return_value = False
        self.form.username_entry.get.return_value = "owner"
        self.form.password_entry.get.return_value = PASSWORD
        # Mock the widgets, run the real production handlers.
        for name in ("_cancel_login_lock", "_set_login_controls", "_lock_message",
                     "start_login_lock", "_refresh_login_lock"):
            setattr(self.form, name, getattr(LoginFrame, name).__get__(self.form, LoginFrame))
        self.form.after.side_effect = ["tick1", "tick2", "tick3", "tick4"]

    def test_countdown_disables_then_updates_and_unlocks(self):
        reader = Mock(side_effect=[299, 298, 1, 0])
        self.form.start_login_lock(300, reader)
        self.assertFalse(self.form.ready)
        self.form._clear_password.assert_called_once()
        self.form._show_error.assert_called_with(str(LoginLocked(300)))
        self.form.after.assert_called_with(1000, self.form._refresh_login_lock)
        self.form.button.state.assert_called_with(["disabled"])
        for n in (299, 298, 1):
            self.form._refresh_login_lock()
            self.assertIn(f"{n}초", self.form.status.configure.call_args.kwargs["text"])
            self.assertFalse(self.form.ready)
        self.form._refresh_login_lock()
        self.assertTrue(self.form.ready)
        self.assertIn("해제", self.form.status.configure.call_args.kwargs["text"])
        self.form.button.state.assert_called_with(["!disabled"])
        self.assertIsNone(self.form._lock_job)
        self.assertIsNone(self.form._lock_reader)

    def test_submit_finally_does_not_reenable_during_lock(self):
        def attempt(*args):
            self.form.start_login_lock(300, lambda: 299)
            return str(LoginLocked(300))
        self.form.on_submit.side_effect = attempt
        LoginFrame.submit(self.form)
        self.assertFalse(self.form.ready)
        self.assertNotIn((["!disabled"],), [c.args for c in self.form.button.state.call_args_list])
        LoginFrame.submit(self.form)
        self.form.on_submit.assert_called_once()

    def test_timer_cancel_and_stale_refresh(self):
        reader = Mock(return_value=299)
        self.form.start_login_lock(300, reader)
        self.form._cancel_login_lock()
        self.form.after_cancel.assert_called_once_with("tick1")
        self.form._refresh_login_lock()
        reader.assert_not_called()
        self.assertIsNone(self.form._lock_job)

    def test_db_failure_keeps_controls_disabled(self):
        self.form.start_login_lock(300, Mock(side_effect=AuthUnavailable("secret fixture")))
        self.form._refresh_login_lock()
        self.assertFalse(self.form.ready)
        self.assertIn("확인할 수 없습니다", self.form.status.configure.call_args.kwargs["text"])
        self.assertNotIn("secret fixture", self.form.status.configure.call_args.kwargs["text"])
        self.assertIsNone(self.form._lock_job)
        self.form.button.state.assert_called_with(["disabled"])

    def test_existing_critical_notice_preserved(self):
        self.form.start_login_lock(300, lambda: 299, notice="감사 로그 저장 실패")
        self.form._refresh_login_lock()
        self.assertIn("299초", self.form.status.configure.call_args.kwargs["text"])
        self.assertIn("감사 로그 저장 실패", self.form.status.configure.call_args.kwargs["text"])


@unittest.skipIf(tk is None, "Tkinter unavailable")
class RealGuiTests(LockFixture):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.controller = None
        self.addCleanup(self.closing)
        p = patch("app.gui.auth_controller.remaining_login_lock_seconds", self.remaining)
        p.start()
        self.addCleanup(p.stop)
        self.controller = AuthController(self.root, self.auth)
        self.root.update()

    def closing(self):
        try:
            if self.controller is not None:
                self.controller.close()
            else:
                self.root.destroy()
        except tk.TclError:
            pass

    def submit(self, password):
        frame = self.controller.login_frame
        frame.username_entry.delete(0, "end")
        frame.username_entry.insert(0, "owner")
        frame.password_entry.delete(0, "end")
        frame.password_entry.insert(0, password)
        frame.button.invoke()
        self.root.update()

    def wait_tick(self):
        self.root.after(1150, self.root.quit)
        self.root.mainloop()

    def test_real_timer_and_login_after_expiry(self):
        for _ in range(MAX_FAILURES):
            self.submit(WRONG)
        frame = self.controller.login_frame
        self.assertIn("300초", frame.status.cget("text"))
        self.assertTrue(frame.button.instate(["disabled"]))
        self.assertEqual(frame.password_entry.get(), "")
        before = self.snapshot()
        self.now += 1
        self.wait_tick()
        self.assertIn("299초", frame.status.cget("text"))
        self.now += LOCK_SECONDS - 1
        self.wait_tick()
        self.assertTrue(frame.button.instate(["!disabled"]))
        self.assertIn("해제", frame.status.cget("text"))
        self.assertEqual(self.snapshot(), before)
        self.submit(PASSWORD)
        self.assertIsNotNone(self.controller.app)
        self.assertFalse(frame.winfo_exists())

    def test_destroy_cancels_scheduled_callback(self):
        self.lock()
        self.controller.show_login()
        frame = self.controller.login_frame
        job = frame._lock_job
        self.assertIsNotNone(job)
        frame.destroy()
        self.controller.login_frame = None
        self.assertIsNone(frame._lock_job)
        self.assertNotIn(job, self.root.tk.splitlist(self.root.tk.call("after", "info")))


if __name__ == "__main__":
    unittest.main()
