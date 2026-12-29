"""STEP 18.4 signup routing, actual Service/SQLite and optional real Tk tests."""
from contextlib import closing
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    import tkinter as tk
except ImportError:
    tk = None

from app.database.connection import get_connection
from app.infrastructure.password_hasher import verify_password
from app.models.auth import (AuthUnavailable, PasswordConfirmationError, PasswordPolicyError,
                             RegistrationClosed, RegistrationInputError, SessionRequired)
from app.services.auth_service import AuthService
from test_auth_service import make_db, PASSWORD, WRONG

if tk is not None:
    from app.gui.auth_controller import AuthController
    from app.gui.auth_views import RegistrationFrame


class ViewStub:
    """A lifecycle-only test double; these tests do not simulate widget rendering."""
    def __init__(self, root, submit, *, ready=True, message=""):
        self.submit = submit
        self.ready = ready
        self.message = message
        self.exists = True

    def winfo_exists(self):
        return self.exists

    def destroy(self):
        self.exists = False

    def winfo_reqwidth(self):
        return 760

    def winfo_reqheight(self):
        return 610


class DbCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-step18-4-")
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "signup.db"
        make_db(self.db)
        self.auth = AuthService(self.db, "BR")

    def query(self, sql, args=()):
        with closing(get_connection(self.db, read_only=True)) as conn:
            return [tuple(row) for row in conn.execute(sql, args)]

    def write(self, sql, args=()):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql, args)

    def assert_unauthenticated(self):
        with self.assertRaises(SessionRequired):
            self.auth.require_session()


@unittest.skipIf(tk is None, "Tkinter not installed")
class ControllerTests(DbCase):
    def setUp(self):
        super().setUp()
        self.root = Mock()
        self.root.winfo_children.return_value = []
        for name in ("RegistrationFrame", "LoginFrame"):
            patcher = patch("app.gui.auth_controller." + name, ViewStub)
            patcher.start()
            self.addCleanup(patcher.stop)
        app = patch("app.gui.auth_controller.AdminApplication")
        self.app_factory = app.start()
        self.addCleanup(app.stop)

    def launch(self):
        self.controller = AuthController(self.root, self.auth, initial="employees")
        return self.controller

    def submit(self, username="admin", display_name="김 관리자", password=PASSWORD, confirmation=PASSWORD):
        return self.controller.submit_registration(username, display_name, password, confirmation)

    def assert_signup_only(self):
        self.assertTrue(self.controller.registration_frame.exists)
        self.assertIsNone(self.controller.login_frame)
        self.assertIsNone(self.controller.app)
        self.assert_unauthenticated()
        self.app_factory.assert_not_called()

    def assert_login_only(self, ready):
        self.assertIsNone(self.controller.registration_frame)
        self.assertTrue(self.controller.login_frame.exists)
        self.assertIs(self.controller.login_frame.ready, ready)
        self.assertIsNone(self.controller.app)
        self.assert_unauthenticated()
        self.app_factory.assert_not_called()

    def test_empty_database_signup_only_and_requested_page_is_gated(self):
        self.launch()
        self.assert_signup_only()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"), [(0,)])
        self.root.protocol.assert_called_once_with("WM_DELETE_WINDOW", self.controller.close)
        self.assertIn("로그인할 수 없습니다", self.controller.submit_login("admin", PASSWORD))

    def test_success_commits_active_account_hash_audit_and_shows_login(self):
        self.launch()
        old = self.controller.registration_frame
        self.assertIsNone(self.submit("  ADMIN  ", "  김 관리자  "))
        self.assertFalse(old.exists)
        self.assert_login_only(True)
        self.assertIn("등록이 완료", self.controller.login_frame.message)
        row = self.query("SELECT admin_id,username,display_name,is_active,password_hash FROM admin_users")[0]
        self.assertEqual(row[1:4], ("admin", "김 관리자", 1))
        self.assertNotEqual(row[4], PASSWORD)
        self.assertTrue(verify_password(PASSWORD, row[4]))
        audit = self.query("SELECT actor_type,action,target_id,after_json FROM audit_logs")
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0][:3], ("SYSTEM","CREATE",row[0]))
        self.assertNotIn(PASSWORD, audit[0][3])
        self.assertNotIn(row[4], audit[0][3])

    def test_admin_login_after_signup_still_requires_password(self):
        self.launch()
        self.submit()
        self.assertIsNotNone(self.controller.submit_login("admin", WRONG))
        self.assert_login_only(True)
        self.assertIsNone(self.controller.submit_login("admin", PASSWORD))
        self.app_factory.assert_called_once()
        self.assertIsNone(self.controller.login_frame)
        self.assertIsNotNone(self.auth.require_session())
        self.assertEqual(self.app_factory.call_args.kwargs["initial"], "employees")

    def test_custom_id_saved_and_login_available(self):
        self.launch()
        self.assertIsNone(self.submit("First.Owner"))
        self.assert_login_only(True)
        self.assertIn("등록한 아이디", self.controller.login_frame.message)
        self.assertEqual(self.query("SELECT username,is_active FROM admin_users"), [("first.owner",1)])
        self.assertIsNotNone(self.controller.submit_login("admin", PASSWORD))
        self.assert_login_only(True)
        self.assertIsNone(self.controller.submit_login("first.owner", PASSWORD))
        self.assertEqual(self.auth.require_session().admin_id,
                         self.query("SELECT admin_id FROM admin_users")[0][0])

    def test_relaunch_existing_account_no_signup(self):
        self.launch()
        self.submit()
        self.controller.close()
        self.launch()
        self.assert_login_only(True)

    def test_custom_account_relaunch_no_signup(self):
        self.auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)
        self.launch()
        self.assert_login_only(True)

    def test_inactive_and_unsupported_rows_close_signup(self):
        for username in ("admin", "custom"):
            with self.subTest(username=username):
                self.write("DELETE FROM admin_users")
                self.write("""INSERT INTO admin_users(admin_id,username,display_name,password_hash,is_active)
                              VALUES('fixture',?,'Old','unsupported-format',0)""", (username,))
                self.launch()
                self.assert_login_only(False)

    def test_invalid_fields_keep_form_and_no_db_mutation(self):
        self.launch()
        for args, expected in (
                (("", "Name", PASSWORD, PASSWORD), RegistrationInputError),
                (("admin", "", PASSWORD, PASSWORD), RegistrationInputError),
                (("admin", "Name", "short", "short"), PasswordPolicyError),
                (("admin", "Name", PASSWORD, WRONG), PasswordConfirmationError)):
            with self.subTest(expected=expected.__name__):
                self.assertIsInstance(self.submit(*args), expected)
                self.assert_signup_only()
                self.assertEqual(self.query("SELECT count(*) FROM admin_users"), [(0,)])
                self.assertEqual(self.query("SELECT count(*) FROM audit_logs"), [(0,)])

    def test_stale_open_form_after_another_instance_registers(self):
        self.launch()
        stale = self.controller.registration_frame
        AuthService(self.db).register_first_admin("admin", "Other", PASSWORD, PASSWORD)
        self.assertIsNone(self.submit("another"))
        self.assertFalse(stale.exists)
        self.assert_login_only(True)
        self.assertIn("종료", self.controller.login_frame.message)
        self.assertEqual(self.query("SELECT username,display_name FROM admin_users"), [("admin","Other")])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs"), [(1,)])

    def test_stale_callback_after_success_cannot_mutate(self):
        self.launch()
        stale = self.controller.registration_frame.submit
        self.submit()
        with patch.object(self.auth, "register_first_admin") as registration:
            self.assertIsInstance(stale("second", "Second", PASSWORD, PASSWORD), RegistrationClosed)
            registration.assert_not_called()
        self.assert_login_only(True)

    def test_unavailable_initial_preflight_fails_closed(self):
        with patch.object(self.auth, "can_register_first_admin", side_effect=AuthUnavailable("DB 오류")), \
                patch.object(self.auth, "check_ready") as ready:
            self.launch()
            ready.assert_not_called()
        self.assert_login_only(False)
        self.assertIn("DB 오류", self.controller.login_frame.message)

    def test_hash_failure_with_rechecked_empty_db_allows_retry(self):
        self.launch()
        with patch("app.services.auth_service.hash_password", side_effect=AuthUnavailable("해싱 오류")):
            self.assertIsInstance(self.submit(), AuthUnavailable)
        self.assert_signup_only()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"), [(0,)])
        self.assertIsNone(self.submit())
        self.assert_login_only(True)

    def test_db_status_unknown_after_failed_submit_disables_signup(self):
        self.launch()
        with patch.object(self.auth, "register_first_admin", side_effect=AuthUnavailable("저장 오류")), \
                patch.object(self.auth, "can_register_first_admin", side_effect=AuthUnavailable("조회 오류")):
            self.assertIsNone(self.submit())
        self.assert_login_only(False)
        self.assertIn("조회 오류", self.controller.login_frame.message)

    def test_commit_uncertain_but_account_exists_closes_signup(self):
        self.launch()
        original = self.auth.register_first_admin
        def registered_then_error(*args):
            original(*args)
            raise AuthUnavailable("결과 확인 실패")
        with patch.object(self.auth, "register_first_admin", side_effect=registered_then_error):
            self.assertIsNone(self.submit())
        self.assert_login_only(True)
        self.assertIn("상태가 변경", self.controller.login_frame.message)
        self.assertNotIn("등록이 완료", self.controller.login_frame.message)

    def test_close_cancels_without_creating_any_account(self):
        self.launch()
        form = self.controller.registration_frame
        self.controller.close()
        self.assertFalse(form.exists)
        self.root.destroy.assert_called_once()
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"), [(0,)])


class FieldStub:
    def __init__(self, value=""):
        self.value = value
        self.flags = set()
        self.focused = False

    def get(self):
        return self.value

    def delete(self, start, end):
        self.value = ""

    def winfo_exists(self):
        return True

    def state(self, states):
        for state in states:
            if state.startswith("!"):
                self.flags.discard(state[1:])
            else:
                self.flags.add(state)

    def instate(self, states):
        return all(state in self.flags for state in states)

    def focus_set(self):
        self.focused = True


@unittest.skipIf(tk is None, "Tkinter not installed")
class FormSubmissionTests(unittest.TestCase):
    """Exercise the production submission handler without Tk rendering."""

    def setUp(self):
        self.frame = Mock()
        self.frame.entries = {key: FieldStub(value) for key, value in (
            ("username","admin"),("display_name","Name"),("password",PASSWORD),("confirmation",PASSWORD))}
        self.frame.submit_button = FieldStub()
        self.frame._clear_secrets = lambda: RegistrationFrame._clear_secrets(self.frame)
        self.frame.winfo_exists.return_value = True
        self.frame.winfo_reqwidth.return_value = 760
        self.frame.winfo_reqheight.return_value = 610
        self.frame.winfo_toplevel.return_value.minsize.return_value = (760,610)

    def submit(self):
        RegistrationFrame.submit(self.frame)

    def test_masks_cleared_before_callback_and_error_focus(self):
        def callback(*args):
            self.assertEqual(args, ("admin","Name",PASSWORD,PASSWORD))
            self.assertEqual(self.frame.entries["password"].get(), "")
            self.assertEqual(self.frame.entries["confirmation"].get(), "")
            self.assertTrue(self.frame.submit_button.instate(["disabled"]))
            return PasswordConfirmationError()
        self.frame.on_submit.side_effect = callback
        self.submit()
        self.assertFalse(self.frame.submit_button.instate(["disabled"]))
        self.assertTrue(self.frame.entries["confirmation"].focused)
        self.assertIn("invalid",self.frame.entries["confirmation"].flags)
        self.assertEqual(self.frame.entries["username"].get(),"admin")
        self.assertEqual(self.frame.entries["display_name"].get(),"Name")

    def test_error_field_state(self):
        self.frame.on_submit.return_value = RegistrationInputError("username","아이디 오류")
        self.submit()
        self.assertTrue(self.frame.entries["username"].focused)
        self.assertIn("invalid", self.frame.entries["username"].flags)
        self.frame.status.configure.assert_called_once_with(text="아이디 오류")

    def test_disabled_button_ignores_repeated_invocation(self):
        self.frame.submit_button.state(["disabled"])
        self.submit()
        self.frame.on_submit.assert_not_called()

    def test_destroyed_form_not_updated_after_success(self):
        self.frame.on_submit.return_value = None
        self.frame.winfo_exists.return_value = False
        self.submit()
        self.frame.status.configure.assert_not_called()
        self.assertTrue(self.frame.submit_button.instate(["disabled"]))

    def test_unexpected_error_has_safe_message_and_no_retry(self):
        self.frame.on_submit.side_effect = RuntimeError("private fixture details")
        self.submit()
        self.assertTrue(self.frame.submit_button.instate(["disabled"]))
        self.assertNotIn("private fixture details", str(self.frame.status.configure.call_args))
        self.assertEqual(self.frame.entries["password"].get(), "")

    def test_enter_uses_same_submit_and_stops_default_event(self):
        self.assertEqual(RegistrationFrame._enter(self.frame, None), "break")
        self.frame.submit.assert_called_once_with()


@unittest.skipIf(tk is None, "Tkinter not installed")
@unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"), "No graphical DISPLAY available")
class RealSignupGuiTests(DbCase):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("Cannot open Tk display: " + str(exc))
        self.addCleanup(self.close_root)
        self.controller = AuthController(self.root, self.auth)
        self.root.update()

    def close_root(self):
        try:
            if self.root.winfo_exists():
                self.controller.close()
        except tk.TclError:
            pass

    def fill(self, username="admin", display_name="Name", password=PASSWORD, confirm=PASSWORD):
        frame = self.controller.registration_frame
        for key,value in zip(("username","display_name","password","confirmation"),
                             (username,display_name,password,confirm)):
            frame.entries[key].delete(0,"end")
            frame.entries[key].insert(0,value)
        return frame

    def test_real_widgets_four_entries_masked_at_minimum_and_resized(self):
        frame = self.controller.registration_frame
        self.assertTrue(frame.winfo_ismapped())
        self.assertIsNone(self.controller.login_frame)
        self.assertIsNone(self.controller.app)
        self.assertEqual(set(frame.entries), {"username","display_name","password","confirmation"})
        for key in ("password","confirmation"):
            self.assertNotEqual(str(frame.entries[key].cget("show")), "")
            self.assertFalse(frame.entries[key].tk.getboolean(frame.entries[key].cget("exportselection")))
        for key in ("username","display_name"):
            self.assertEqual(str(frame.entries[key].cget("show")), "")
        width,height = self.root.minsize()
        for w,h in ((width,height),(width+180,height+100)):
            self.root.geometry(f"{w}x{h}")
            self.root.update()
            for widget in (*frame.entries.values(),frame.submit_button):
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),
                                     self.root.winfo_rooty()+self.root.winfo_height())

    def test_real_submit_mismatch_clears_secrets_and_keeps_name(self):
        frame = self.fill(confirm=WRONG)
        frame.submit_button.invoke()
        self.root.update()
        self.assertTrue(frame.winfo_exists())
        self.assertIn("일치하지",frame.status.cget("text"))
        self.assertEqual(frame.entries["password"].get(),"")
        self.assertEqual(frame.entries["confirmation"].get(),"")
        self.assertEqual(frame.entries["display_name"].get(),"Name")
        self.assertTrue(frame.entries["confirmation"].instate(["invalid"]))
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(0,)])

    def test_real_button_creates_active_admin_then_explicit_login(self):
        frame = self.fill()
        frame.submit_button.invoke()
        self.root.update()
        self.assertFalse(frame.winfo_exists())
        self.assertIsNone(self.controller.registration_frame)
        self.assertIsNone(self.controller.app)
        self.assert_unauthenticated()
        self.assertTrue(self.controller.login_frame.winfo_ismapped())
        self.assertIn("등록이 완료",self.controller.login_frame.status.cget("text"))
        self.controller.login_frame.username_entry.insert(0,"admin")
        self.controller.login_frame.entry.insert(0,PASSWORD)
        self.controller.login_frame.button.invoke()
        self.root.update()
        self.assertIsNotNone(self.controller.app)
        self.assertIsNotNone(self.auth.require_session())

    def test_real_competing_instance_removes_open_form(self):
        frame = self.fill("second")
        AuthService(self.db).register_first_admin("admin","First",PASSWORD,PASSWORD)
        frame.submit_button.invoke()
        self.root.update()
        self.assertFalse(frame.winfo_exists())
        self.assertTrue(self.controller.login_frame.winfo_ismapped())
        self.assertEqual(self.query("SELECT username FROM admin_users"),[("admin",)])


if __name__ == "__main__":
    unittest.main()
