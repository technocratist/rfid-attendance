"""STEP 18.5 named authentication and login form; temporary SQLite DBs only."""
from contextlib import closing
import json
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
from app.infrastructure.password_hasher import hash_password, verify_password
from app.models.auth import (AuthSetupRequired, AuthUnavailable, InvalidPassword, LoginLocked, SessionRequired)
from app.repositories.admin_repository import THROTTLE_KEY
from app.services.auth_service import AuthService
from test_auth_service import make_db, PASSWORD, WRONG, NEW_PASSWORD

if tk is not None:
    from app.gui.auth_controller import AuthController
    from app.gui.auth_views import LoginFrame


class DbCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-step18-5-")
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "login.db"
        make_db(self.db)
        self.time = 1800000000
        self.auth = self.service()

    def service(self):
        return AuthService(self.db, "BR", now=lambda: self.time)

    def query(self, sql, args=()):
        with closing(get_connection(self.db, read_only=True)) as conn:
            return [tuple(row) for row in conn.execute(sql, args)]

    def write(self, sql, args=()):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql, args)

    def first(self, username="owner", password=PASSWORD):
        return self.auth.register_first_admin(username, "First Owner", password, password)

    def second(self, username="manager", password=NEW_PASSWORD):
        return self.auth.register_additional_admin(username, "Second Manager", password, password)

    def no_session(self, auth=None):
        with self.assertRaises(SessionRequired):
            (auth or self.auth).require_session()

    def throttle(self):
        rows = self.query("SELECT value_json FROM app_settings WHERE setting_key=?", (THROTTLE_KEY,))
        return json.loads(rows[0][0]) if rows else None


class NamedLoginTests(DbCase):
    def test_empty_database_requires_registration_not_login(self):
        with self.assertRaises(AuthSetupRequired):
            self.auth.check_ready()
        with self.assertRaises(AuthSetupRequired):
            self.auth.login("owner", PASSWORD)
        self.no_session()
        self.assertIsNone(self.throttle())

    def test_registered_non_admin_can_login_with_canonical_id(self):
        account = self.first("  First.Owner  ")
        self.auth.check_ready()
        self.no_session()
        for entered in ("first.owner", " FIRST.OWNER "):
            session = self.auth.login(entered, PASSWORD)
            self.assertEqual((session.admin_id, session.display_name, session.branch_id),
                             (account.admin_id, "First Owner", "b"))
            self.assertEqual(session, self.auth.require_session())

    def test_legacy_admin_password_only_and_explicit_pair_compatible(self):
        admin_id = self.auth.initialize(PASSWORD)
        for login in (lambda: self.auth.login("ADMIN", PASSWORD),
                      lambda: self.auth.login(PASSWORD),
                      lambda: self.auth.login(password=PASSWORD)):
            self.assertEqual(login().admin_id, admin_id)

    def test_unknown_invalid_and_wrong_credentials_same_error_and_throttle(self):
        self.first()
        messages = []
        for username, password in (("missing",PASSWORD),("owner",WRONG),("owner' OR 1=1 --",PASSWORD),
                                   ("",PASSWORD)):
            with self.assertRaises(InvalidPassword) as exc:
                self.auth.login(username,password)
            messages.append(str(exc.exception))
            self.no_session()
        self.assertEqual(len(set(messages)),1)
        self.assertEqual(self.throttle()["failures"],4)
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"),[(1,)])

    def test_empty_id_never_falls_back_to_admin(self):
        self.auth.initialize(PASSWORD)
        for bad in ("",None, "missing"):
            with self.assertRaises(InvalidPassword):
                self.auth.login(bad,PASSWORD)
            self.no_session()

    def test_dummy_true_cannot_authenticate_missing_or_inactive(self):
        self.first()
        self.auth.login("owner",PASSWORD)
        self.second()
        self.write("UPDATE admin_users SET is_active=0 WHERE username='manager'")
        with patch("app.services.auth_service.verify_password",return_value=True) as verify:
            for user in ("ghost","manager"):
                with self.assertRaises(InvalidPassword):
                    self.auth.login(user,PASSWORD)
                self.no_session()
            self.assertEqual(verify.call_count,2)
            self.assertEqual(verify.call_args_list[0].args[1],verify.call_args_list[1].args[1])

    def test_distinct_accounts_use_matching_password_and_identity(self):
        first = self.first()
        self.auth.login("owner",PASSWORD)
        second = self.second()
        with self.assertRaises(InvalidPassword):
            self.auth.login("manager",PASSWORD)
        self.no_session()
        self.assertEqual(self.auth.login("manager",NEW_PASSWORD).admin_id,second.admin_id)
        self.assertEqual(self.auth.login("owner",PASSWORD).admin_id,first.admin_id)
        self.assertIsNone(self.throttle())

    def test_same_password_accounts_not_confused(self):
        first = self.first()
        self.auth.login("owner",PASSWORD)
        second = self.second(password=PASSWORD)
        self.assertEqual(self.auth.login("manager",PASSWORD).admin_id,second.admin_id)
        self.assertEqual(self.auth.login("owner",PASSWORD).admin_id,first.admin_id)

    def test_password_exact_case_and_spaces_preserved(self):
        self.first(password=PASSWORD+" ")
        for wrong in (PASSWORD, PASSWORD.lower()+" "):
            with self.assertRaises(InvalidPassword):
                self.auth.login("owner",wrong)
        self.auth.login("owner",PASSWORD+" ")

    def test_all_inactive_not_ready_and_named_login_fails(self):
        self.first()
        self.write("UPDATE admin_users SET is_active=0")
        with self.assertRaises(AuthUnavailable):
            self.auth.check_ready()
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner",PASSWORD)
        self.no_session()

    def test_corrupt_account_does_not_block_other_valid_account(self):
        self.first()
        self.auth.login("owner",PASSWORD)
        self.second()
        self.write("UPDATE admin_users SET password_hash='invalid-hash' WHERE username='owner'")
        self.auth.check_ready()
        with self.assertRaises(AuthUnavailable):
            self.auth.login("owner",PASSWORD)
        self.no_session()
        self.auth.login("manager",NEW_PASSWORD)
        self.assertEqual(self.query("SELECT password_hash FROM admin_users WHERE username='owner'"),
                         [("invalid-hash",)])

    def test_limiter_shared_across_named_accounts_and_restarts(self):
        self.first()
        self.auth.login("owner",PASSWORD)
        self.second()
        for user in ("owner","ghost","manager","owner"):
            with self.assertRaises(InvalidPassword):
                self.service().login(user,WRONG)
        with self.assertRaises(LoginLocked):
            self.service().login("ghost",WRONG)
        with self.assertRaises(LoginLocked):
            self.service().login("owner",PASSWORD)
        with self.assertRaises(LoginLocked):
            self.service().login("manager",NEW_PASSWORD)
        self.time += 300
        self.service().login("manager",NEW_PASSWORD)
        self.assertIsNone(self.throttle())

    def test_invalid_limiter_blocks_named_login_without_kdf(self):
        self.first()
        self.write("INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)",(THROTTLE_KEY,'{}'))
        with patch("app.services.auth_service.verify_password") as verify:
            with self.assertRaises(AuthUnavailable):
                self.auth.login("owner",PASSWORD)
            verify.assert_not_called()
        self.no_session()

    def test_failed_commit_does_not_grant_session(self):
        self.first()
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner",WRONG)
        self.write("""CREATE TRIGGER fail_reset BEFORE DELETE ON app_settings
                      BEGIN SELECT RAISE(ABORT,'failed reset fixture'); END""")
        with self.assertRaises(AuthUnavailable):
            self.auth.login("owner",PASSWORD)
        self.no_session()
        self.assertEqual(self.throttle()["failures"],1)

    def test_database_error_revokes_preexisting_session(self):
        self.first()
        self.auth.login("owner",PASSWORD)
        self.write("PRAGMA user_version=99")
        with self.assertRaises(AuthUnavailable):
            self.auth.login("owner",PASSWORD)
        self.write("PRAGMA user_version=1")
        self.no_session()

    def test_session_revalidates_exact_custom_account(self):
        first = self.first()
        self.auth.login("owner",PASSWORD)
        second = self.second()
        other = self.service()
        other.login("manager",NEW_PASSWORD)
        self.write("UPDATE admin_users SET is_active=0 WHERE admin_id=?",(second.admin_id,))
        self.assertEqual(self.auth.require_session().admin_id,first.admin_id)
        self.no_session(other)
        self.write("UPDATE admin_users SET is_active=0 WHERE admin_id=?",(first.admin_id,))
        self.no_session()

    def test_custom_password_change_only_updates_logged_in_id_and_audits_actor(self):
        first = self.first()
        self.auth.login("owner",PASSWORD)
        second = self.second()
        other = self.service()
        other.login("owner",PASSWORD)
        before = dict(self.query("SELECT admin_id,password_hash FROM admin_users"))
        self.auth.change_password(PASSWORD,WRONG)
        after = dict(self.query("SELECT admin_id,password_hash FROM admin_users"))
        self.assertEqual(before[second.admin_id],after[second.admin_id])
        self.assertNotEqual(before[first.admin_id],after[first.admin_id])
        self.assertTrue(verify_password(WRONG,after[first.admin_id]))
        self.no_session()
        self.no_session(other)
        audit=self.query("SELECT admin_id,target_id,actor_type,after_json FROM audit_logs WHERE action='UPDATE'")[0]
        self.assertEqual(audit[:3],(first.admin_id,first.admin_id,"ADMIN"))
        self.assertNotIn(WRONG,audit[3])
        self.assertNotIn(after[first.admin_id],audit[3])
        self.auth.login("owner",WRONG)

    def test_custom_authenticated_admin_adds_other_account_with_correct_audit_actor(self):
        first = self.first()
        self.auth.login("owner",PASSWORD)
        second = self.second()
        self.assertEqual(self.auth.require_session().admin_id,first.admin_id)
        self.assertEqual(self.query("SELECT admin_id,target_id FROM audit_logs WHERE actor_type='ADMIN'"),
                         [(first.admin_id,second.admin_id)])


class FrameStub:
    def __init__(self,root,submit,*,ready=True,message=""):
        self.ready = ready
        self.message = message
        self.submit = submit
        self.exists = True
    def winfo_exists(self): return self.exists
    def destroy(self): self.exists = False
    def winfo_reqwidth(self): return 760
    def winfo_reqheight(self): return 500


@unittest.skipIf(tk is None,"Tkinter not installed")
class LoginControllerTests(DbCase):
    def setUp(self):
        super().setUp()
        self.account=self.first()
        self.root=Mock()
        self.root.winfo_children.return_value=[]
        frame=patch("app.gui.auth_controller.LoginFrame",FrameStub)
        frame.start()
        self.addCleanup(frame.stop)
        app=patch("app.gui.auth_controller.AdminApplication")
        self.factory=app.start()
        self.addCleanup(app.stop)
        self.controller=AuthController(self.root,self.auth)

    def test_named_login_builds_default_dashboard_only_after_auth(self):
        frame=self.controller.login_frame
        self.assertTrue(frame.ready)
        self.factory.assert_not_called()
        def create(*args,**kwargs):
            self.assertEqual(kwargs["initial"],"home")
            self.assertEqual(kwargs["authorize"]().admin_id,self.account.admin_id)
            return Mock()
        self.factory.side_effect=create
        self.assertIsNone(self.controller.submit_login("owner",PASSWORD))
        self.assertFalse(frame.exists)
        self.assertIsNone(self.controller.login_frame)
        self.assertIsNotNone(self.controller.app)

    def test_failure_keeps_login_no_protected_constructor(self):
        msg=self.controller.submit_login("ghost",PASSWORD)
        self.assertIn("아이디 또는 비밀번호",msg)
        self.factory.assert_not_called()
        self.no_session()
        self.assertTrue(self.controller.login_frame.exists)
        self.assertIsNone(self.controller.app)

    def test_partial_shell_error_cleans_widgets_and_session(self):
        frame=self.controller.login_frame
        partial=Mock()
        self.root.winfo_children.side_effect=[[frame],[frame,partial]]
        self.factory.side_effect=RuntimeError("fixture private detail")
        msg=self.controller.submit_login("owner",PASSWORD)
        self.assertIn("관리자 화면",msg)
        self.assertNotIn("fixture private detail",msg)
        self.no_session()
        partial.destroy.assert_called_once()
        self.assertIsNone(self.controller.app)
        self.assertTrue(frame.exists)

    def test_logout_then_login_requests_fresh_credentials(self):
        self.controller.submit_login("owner",PASSWORD)
        self.controller.show_login()
        self.no_session()
        self.assertIsNone(self.controller.app)
        self.assertTrue(self.controller.login_frame.ready)

    def test_disabled_login_view_cannot_trigger_service(self):
        self.write("UPDATE admin_users SET is_active=0")
        self.controller.show_login()
        self.assertFalse(self.controller.login_frame.ready)
        with patch.object(self.auth,"login") as attempt:
            self.assertIsNotNone(self.controller.submit_login("owner",PASSWORD))
            attempt.assert_not_called()
        self.factory.assert_not_called()


@unittest.skipIf(tk is None,"Tkinter not installed")
class LoginFormTests(unittest.TestCase):
    """Call production handlers with small widget mocks, without a graphical root."""
    def setUp(self):
        self.form=Mock()
        self.form.ready=True
        self.form._mask="•"
        self.form.username_entry.get.return_value="owner"
        self.form.password_entry.get.return_value=PASSWORD
        self.form.button.instate.return_value=False
        self.form.show_password.get.return_value=True
        self.form._is_alive.return_value=True
        self.form._mask_password.side_effect=lambda: LoginFrame._mask_password(self.form)
        self.form._clear_password.side_effect=lambda: LoginFrame._clear_password(self.form)
        self.form.on_submit.return_value="아이디 또는 비밀번호가 올바르지 않습니다."

    def test_toggle_reveal_and_hide_without_changing_value(self):
        LoginFrame._toggle_password(self.form)
        self.form.password_entry.configure.assert_called_with(show="")
        self.form.show_password.get.return_value=False
        LoginFrame._toggle_password(self.form)
        self.form.password_entry.configure.assert_called_with(show="•")
        self.form.password_entry.delete.assert_not_called()

    def test_submit_re_masks_and_clears_before_call(self):
        def callback(username,password):
            self.assertEqual((username,password),("owner",PASSWORD))
            self.form.show_password.set.assert_called_with(False)
            self.form.password_entry.configure.assert_called_with(show="•")
            self.form.password_entry.delete.assert_called_with(0,"end")
            self.form.button.state.assert_called_with(["disabled"])
            return "오류"
        self.form.on_submit.side_effect=callback
        LoginFrame.submit(self.form)
        self.form._show_error.assert_called_once_with("오류")
        self.form.password_entry.focus_set.assert_called_once()
        self.form.username_entry.delete.assert_not_called()
        self.form.button.state.assert_called_with(["!disabled"])

    def test_empty_id_or_password_local_validation(self):
        for user,pw in (("",PASSWORD),("owner","")):
            with self.subTest(user=user):
                self.form.username_entry.get.return_value=user
                self.form.password_entry.get.return_value=pw
                LoginFrame.submit(self.form)
        self.form.on_submit.assert_not_called()

    def test_disabled_or_busy_does_not_submit(self):
        self.form.ready=False
        LoginFrame.submit(self.form)
        self.form.ready=True
        self.form.button.instate.return_value=True
        LoginFrame.submit(self.form)
        self.form.on_submit.assert_not_called()

    def test_unexpected_callback_error_not_shown_raw(self):
        self.form.on_submit.side_effect=RuntimeError("fixture secret detail")
        LoginFrame.submit(self.form)
        self.assertNotIn("fixture secret detail",str(self.form._show_error.call_args))
        self.form.password_entry.delete.assert_called_once()

    def test_successful_callback_destroys_form_without_reenabling(self):
        self.form.on_submit.return_value=None
        self.form._is_alive.return_value=False
        LoginFrame.submit(self.form)
        self.form._show_error.assert_not_called()
        self.form.button.state.assert_called_once_with(["disabled"])

    def test_enter_routes_to_submit_and_blocks_default_binding(self):
        self.assertEqual(LoginFrame._enter(self.form,None),"break")
        self.form.submit.assert_called_once()


@unittest.skipIf(tk is None,"Tkinter not installed")
@unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"),"No graphical DISPLAY available")
class RealLoginGuiTests(DbCase):
    def setUp(self):
        super().setUp()
        self.account=self.first()
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("Cannot open Tk display: "+str(exc))
        self.addCleanup(self.close)
        self.callback_errors=[]
        self.root.report_callback_exception=lambda typ,val,tb:self.callback_errors.append(typ)
        self.controller=AuthController(self.root,self.auth)
        self.root.update()

    def close(self):
        try:
            if self.root.winfo_exists():
                self.controller.close()
        except tk.TclError:
            pass
        self.assertEqual(self.callback_errors,[])

    def fill(self,username="owner",password=PASSWORD):
        frame=self.controller.login_frame
        for entry,value in ((frame.username_entry,username),(frame.password_entry,password)):
            entry.delete(0,"end")
            entry.insert(0,value)
        return frame

    def test_reveal_toggle_and_failed_login_remask_clear(self):
        frame=self.fill(password=WRONG)
        self.assertTrue(frame.password_entry.cget("show"))
        frame.reveal_button.invoke()
        self.assertEqual(frame.password_entry.cget("show"),"")
        self.assertEqual(frame.password_entry.get(),WRONG)
        frame.reveal_button.invoke()
        self.assertTrue(frame.password_entry.cget("show"))
        frame.reveal_button.invoke()
        frame.button.invoke()
        self.root.update()
        self.assertTrue(frame.password_entry.cget("show"))
        self.assertFalse(frame.show_password.get())
        self.assertEqual(frame.password_entry.get(),"")
        self.assertEqual(frame.username_entry.get(),"owner")
        self.assertIn("아이디 또는 비밀번호",frame.status.cget("text"))
        self.no_session()

    def test_custom_login_dashboard_logout_and_new_masked_form(self):
        frame=self.fill()
        frame.button.invoke()
        self.root.update()
        self.assertFalse(frame.winfo_exists())
        self.assertEqual(self.controller.app.active_key,"home")
        self.assertEqual(self.auth.require_session().admin_id,self.account.admin_id)
        self.controller.app.logout_button.invoke()
        self.root.update()
        new=self.controller.login_frame
        self.assertTrue(new.winfo_ismapped())
        self.assertEqual(new.username_entry.get(),"")
        self.assertEqual(new.password_entry.get(),"")
        self.assertTrue(new.password_entry.cget("show"))
        self.no_session()

    def test_empty_fields_and_resize_keep_form_visible(self):
        frame=self.controller.login_frame
        frame.button.invoke()
        self.root.update()
        self.assertIn("모두 입력",frame.status.cget("text"))
        width,height=self.root.minsize()
        for w,h in ((width,height),(width+180,height+100)):
            self.root.geometry(f"{w}x{h}")
            self.root.update()
            for widget in (frame.username_entry,frame.password_entry,frame.reveal_button,frame.button):
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),
                                     self.root.winfo_rooty()+self.root.winfo_height())
        self.no_session()

    def test_inactive_account_form_disabled(self):
        self.write("UPDATE admin_users SET is_active=0")
        self.controller.show_login()
        self.root.update()
        frame=self.controller.login_frame
        for widget in (frame.username_entry,frame.password_entry,frame.reveal_button,frame.button):
            self.assertTrue(widget.instate(["disabled"]))
        self.no_session()


if __name__ == "__main__":
    unittest.main()
