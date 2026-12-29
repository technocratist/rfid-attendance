"""STEP 18.6: bound session access, revocation and protected actions.

All database fixtures are temporary. GUI unit tests use stand-ins for Tk
widgets; the final class requires an actual graphical display.
"""
from dataclasses import FrozenInstanceError, replace
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.models.auth import AuthUnavailable, SessionRequired
from app.services.admin_session_access import AdminSessionAccess
from app.services.dashboard_service import DashboardService
from test_admin_login import DbCase, FrameStub, PASSWORD, NEW_PASSWORD, tk

if tk is not None:
    from app.gui.application import AdminApplication
    from app.gui.auth_controller import AuthController, SESSION_CHECK_INTERVAL_MS


class SessionTests(DbCase):
    def bind(self):
        return AdminSessionAccess(self.auth, self.auth.login("owner", PASSWORD))

    def test_anonymous_denied_before_database_or_hashing(self):
        with patch("app.services.auth_service.get_connection") as conn, \
                patch("app.services.auth_service.hash_password") as derive:
            for fn in (self.auth.require_session,
                       lambda: self.auth.register_additional_admin("new", "New", PASSWORD, PASSWORD),
                       lambda: self.auth.change_password(PASSWORD, NEW_PASSWORD)):
                with self.assertRaises(SessionRequired):
                    fn()
            conn.assert_not_called()
            derive.assert_not_called()

    def test_session_contains_only_immutable_identity(self):
        account = self.first()
        access = self.bind()
        s = access.session
        self.assertEqual((s.admin_id, s.username, s.display_name, s.branch_id, s.authenticated_at),
                         (account.admin_id, "owner", "First Owner", "b", self.time))
        self.assertFalse(hasattr(s, "password_hash"))
        self.assertNotIn(PASSWORD, repr(s))
        with self.assertRaises(FrozenInstanceError):
            s.username = "other"
        self.assertIs(access.require_session(), s)
        # No persisted session can be restored by constructing another service.
        with self.assertRaises(SessionRequired):
            self.service().require_session()

    def test_stale_and_forged_sessions_cannot_use_new_login(self):
        self.first()
        old = self.bind()
        self.auth.logout()
        new = self.bind()
        self.assertEqual(old.session, new.session)
        self.assertIsNot(old.session, new.session)
        forged = AdminSessionAccess(self.auth, replace(new.session))
        with patch("app.services.auth_service.get_connection") as conn, \
                patch("app.services.auth_service.hash_password") as derive:
            for access in (old, forged):
                for fn in (access.require_session,
                           lambda: access.register_additional_admin("new", "New", PASSWORD, PASSWORD),
                           lambda: access.change_password(PASSWORD, NEW_PASSWORD)):
                    with self.assertRaises(SessionRequired):
                        fn()
            conn.assert_not_called()
            derive.assert_not_called()
        self.assertFalse(self.auth.logout(expected_session=old.session))
        self.assertIs(new.require_session(), new.session)
        self.assertEqual(self.query("SELECT count(*) FROM admin_users"), [(1,)])

    def test_binding_requires_session_object(self):
        with self.assertRaises(SessionRequired):
            AdminSessionAccess(self.auth, None)

    def test_logout_revokes_bound_session(self):
        self.first()
        access = self.bind()
        self.assertTrue(self.auth.logout(expected_session=access.session))
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.no_session()

    def test_disable_revokes_account(self):
        self.first()
        access = self.bind()
        self.write("UPDATE admin_users SET is_active=0")
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.no_session()

    def test_rename_revokes_account(self):
        self.first()
        access = self.bind()
        self.write("UPDATE admin_users SET display_name='Changed'")
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.no_session()

    def test_password_change_elsewhere_revokes_session(self):
        self.first()
        access = self.bind()
        other = self.service()
        other.login("owner", PASSWORD)
        other.change_password(PASSWORD, NEW_PASSWORD)
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.no_session()

    def test_other_account_disable_does_not_revoke_current(self):
        self.first()
        access = self.bind()
        access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        self.write("UPDATE admin_users SET is_active=0 WHERE username='manager'")
        self.assertIs(access.require_session(), access.session)

    def test_database_failure_revokes_session(self):
        self.first()
        access = self.bind()
        with patch("app.services.auth_service.get_connection",
                   side_effect=sqlite3.OperationalError("PRIVATE path")):
            with self.assertRaises(AuthUnavailable) as err:
                access.require_session()
            self.assertNotIn("PRIVATE", str(err.exception))
        self.no_session()

    def test_check_is_read_only_and_ignores_wall_clock_jump(self):
        self.first()
        access = self.bind()
        before = self.query("SELECT * FROM admin_users")
        self.time += 86400
        from app.database.connection import get_connection
        with patch("app.services.auth_service.get_connection", wraps=get_connection) as conn:
            self.assertIs(access.require_session(), access.session)
            conn.assert_called_once_with(self.db, read_only=True)
        self.assertEqual(self.query("SELECT * FROM admin_users"), before)

    def test_username_change_revokes_account(self):
        self.first()
        access = self.bind()
        self.write("UPDATE admin_users SET username='renamed'")
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.no_session()

    def test_branch_context_change_revokes_session(self):
        self.first()
        access = self.bind()
        self.auth.branch_id = "different-branch"
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.no_session()

    def test_unexpected_verification_error_revokes_without_leaking_detail(self):
        self.first()
        access = self.bind()
        with patch("app.services.auth_service.AdminRepository.get_credential_by_id",
                   side_effect=TypeError("PRIVATE error")):
            with self.assertRaises(AuthUnavailable) as err:
                access.require_session()
        self.assertNotIn("PRIVATE", str(err.exception))
        self.no_session()

    def test_schema_failure_revokes_session(self):
        self.first()
        access = self.bind()
        self.write("PRAGMA user_version=99")
        with self.assertRaises(AuthUnavailable):
            access.require_session()
        self.no_session()

    def test_bound_password_change_logs_out(self):
        self.first()
        access = self.bind()
        access.change_password(PASSWORD, NEW_PASSWORD)
        self.no_session()
        self.auth.login("owner", NEW_PASSWORD)

    def test_dashboard_rechecks_same_session_after_query(self):
        self.first()
        access = self.bind()
        # A fixture DB may not contain the review policy; stub just that
        # lookup and the summary so the real authorization paths are tested.
        with patch("app.services.dashboard_service.SettingsRepository") as settings, \
                patch("app.services.dashboard_service.DashboardRepository") as repo:
            settings.return_value.positive_int.return_value = 3600
            def change_identity(*args):
                self.auth.logout()
                self.bind()
                return object()
            repo.return_value.summary.side_effect = change_identity
            with self.assertRaises(SessionRequired):
                DashboardService(self.db, access).load()
            repo.return_value.summary.assert_called_once()
        self.auth.require_session()

    def test_dashboard_rejects_stale_session_before_read(self):
        self.first()
        old = self.bind()
        new = self.bind()
        with patch("app.services.dashboard_service.get_connection") as conn:
            with self.assertRaises(SessionRequired):
                DashboardService(self.db, old).load()
            conn.assert_not_called()
        self.assertIs(new.require_session(), new.session)


@unittest.skipIf(tk is None, "Tkinter not installed")
class ControllerSessionTests(DbCase):
    def setUp(self):
        super().setUp()
        self.first()
        self.root = Mock()
        self.root.winfo_children.return_value = []
        self.root.after.return_value = "session-job"
        for name, value in (("LoginFrame", FrameStub), ("AdminApplication", Mock()),
                            ("PasswordChangeDialog", Mock())):
            p = patch("app.gui.auth_controller." + name, value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.controller = AuthController(self.root, self.auth)

    def login(self):
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.assertIsNotNone(self.controller.app)
        return self.controller._session_access

    def callback(self):
        return self.root.after.call_args.args[1]

    def test_timer_only_after_login_and_cancel_on_logout(self):
        self.root.after.assert_not_called()
        self.login()
        self.assertEqual(self.root.after.call_args.args[0], SESSION_CHECK_INTERVAL_MS)
        self.controller.show_login()
        self.root.after_cancel.assert_called_once_with("session-job")
        self.assertIsNone(self.controller._session_access)
        self.no_session()

    def test_valid_poll_reschedules(self):
        access = self.login()
        self.callback()()
        self.assertEqual(self.root.after.call_count, 2)
        self.assertIs(self.controller._session_access, access)

    def test_revocation_poll_destroys_app_and_dialog(self):
        self.login()
        app = self.controller.app
        self.controller.open_change()
        dialog = self.controller.dialog
        self.write("UPDATE admin_users SET is_active=0")
        self.callback()()
        app.destroy.assert_called_once()
        dialog.destroy.assert_called_once()
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.controller.dialog)
        self.assertIsNone(self.controller._session_check_job)
        self.assertFalse(self.controller.login_frame.ready)
        self.no_session()

    def test_db_unavailable_poll_fails_closed(self):
        self.login()
        with patch("app.services.auth_service.get_connection",
                   side_effect=sqlite3.OperationalError("PRIVATE DB")):
            self.callback()()
        self.assertIsNone(self.controller.app)
        self.assertFalse(self.controller.login_frame.ready)
        self.assertNotIn("PRIVATE", self.controller.login_frame.message)

    def test_stale_timer_logout_and_password_callback_cannot_use_new_login(self):
        self.login()
        old_poll = self.callback()
        old_shell = self.AdminApplication.call_args.kwargs
        self.controller.open_change()
        old_submit = self.PasswordChangeDialog.call_args.args[2]
        self.controller.show_login()
        new = self.login()
        self.controller.open_change()
        self.root.after.reset_mock()
        old_poll()
        old_shell["on_logout"]("stale")
        old_shell["on_change_password"]()
        with patch.object(self.auth, "change_password") as change:
            self.assertIsNotNone(old_submit(PASSWORD, NEW_PASSWORD, NEW_PASSWORD))
            change.assert_not_called()
        self.root.after.assert_not_called()
        self.assertIs(self.controller._session_access, new)
        self.assertIs(new.require_session(), new.session)

    def test_password_dialog_access_denied_without_login(self):
        self.controller.open_change()
        self.PasswordChangeDialog.assert_not_called()
        self.assertIsNotNone(self.controller.submit_change(PASSWORD, NEW_PASSWORD))

    def test_close_cancels_timer(self):
        self.login()
        self.controller.close()
        self.root.after_cancel.assert_called_once_with("session-job")
        self.root.destroy.assert_called_once()
        self.no_session()


@unittest.skipIf(tk is None, "Tkinter not installed")
class ProtectedActionTests(unittest.TestCase):
    def test_protected_loader_rejects_before_read(self):
        app = Mock()
        app._require_access.side_effect = SessionRequired()
        loader = Mock()
        with self.assertRaises(SessionRequired):
            AdminApplication._load_protected(app, loader)
        loader.assert_not_called()

    def test_protected_loader_rejects_after_read(self):
        app = Mock()
        app._require_access.side_effect = [Mock(), SessionRequired()]
        loader = Mock(return_value=123)
        with self.assertRaises(SessionRequired):
            AdminApplication._load_protected(app, loader)
        loader.assert_called_once()

    def test_route_and_password_action_blocked(self):
        app = Mock(_initializing=False)
        app._require_access.side_effect = SessionRequired()
        self.assertFalse(AdminApplication.show_page(app, "employees"))
        app.navigator.show.assert_not_called()
        self.assertFalse(AdminApplication.open_password_change(app))
        app.on_change_password.assert_not_called()

    def test_denial_hides_shell_and_queues_single_logout(self):
        app = Mock(_closed=False, _access_failed=False, _initializing=False)
        AdminApplication._deny_access(app, SessionRequired("Login required"))
        AdminApplication._deny_access(app, SessionRequired())
        self.assertTrue(app._access_failed)
        app.pack_forget.assert_called_once()
        app.after_idle.assert_called_once()
        AdminApplication._deliver_denial(app, "Login required")
        app.on_logout.assert_called_once_with("Login required")

    def test_db_context_cannot_bypass_authorization_with_empty_callback(self):
        with self.assertRaises(SessionRequired):
            AdminApplication(Mock(), authorize=lambda: None, context=Mock(),
                             on_logout=Mock(), on_change_password=Mock())


@unittest.skipIf(tk is None, "Tkinter not installed")
class RealSessionGuiTests(DbCase):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.addCleanup(self.root.destroy)
        self.first()
        from app.gui.context import AdminContext, AdminSettings
        self.controller = AuthController(
            self.root, self.auth, context=AdminContext(
                settings=AdminSettings(self.db, branch_code="BR"), auth=self.auth))
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.app = self.controller.app
        self.assertIsNotNone(self.app)
        self.root.update()

    def test_revoked_dashboard_refresh_hides_and_destroys_shell(self):
        page = self.app.pages["home"]
        self.write("UPDATE admin_users SET is_active=0")
        page.refresh_button.invoke()
        self.assertFalse(self.app.winfo_ismapped())
        self.root.update()
        self.assertFalse(self.app.winfo_exists())
        self.assertIsNone(self.controller.app)

    def test_revoked_system_refresh_hides_and_destroys_shell(self):
        self.app.show_page("system")
        page = self.app.pages["system"]
        self.write("UPDATE admin_users SET is_active=0")
        page.refresh_button.invoke()
        self.assertFalse(self.app.winfo_ismapped())
        self.root.update()
        self.assertIsNone(self.controller.app)

    def test_logout_cancels_session_timer_and_clears_cached_pages(self):
        self.assertIn("First Owner (owner)", self.app.status_bar.state_label.cget("text"))
        self.app.show_page("employees")
        job = self.controller._session_check_job
        self.app.logout_button.invoke()
        self.root.update()
        self.assertNotIn(job, self.root.tk.call("after", "info"))
        self.assertFalse(self.app.winfo_exists())
        self.no_session()


if __name__ == "__main__":
    unittest.main()
