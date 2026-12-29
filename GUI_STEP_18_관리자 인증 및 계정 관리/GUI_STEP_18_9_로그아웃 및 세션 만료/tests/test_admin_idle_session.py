"""STEP 18.9 idle session lifecycle, without touching production databases."""
import unittest
from unittest.mock import Mock, patch

from app.gui.bootstrap import build_parser, main
from app.gui.context import AdminContext, AdminSettings
from app.infrastructure.password_hasher import hash_password
from app.models.auth import (AuthUnavailable, DEFAULT_IDLE_TIMEOUT_SECONDS,
                             SessionExpired, SessionRequired, InvalidPassword,
                             validate_idle_timeout_seconds)
from app.services.admin_session_access import AdminSessionAccess
from app.services.auth_service import AuthService
from app.repositories.admin_repository import AdminRepository
from test_admin_login import DbCase, FrameStub, PASSWORD, NEW_PASSWORD, WRONG, tk

if tk is not None:
    from app.gui.auth_controller import AuthController
    from app.gui.session_activity import SessionActivityTracker


class ClockCase(DbCase):
    def setUp(self):
        self.elapsed = 100
        super().setUp()
        self.first()

    def service(self):
        return AuthService(self.db, "BR", now=lambda: self.time,
                           monotonic=lambda: self.elapsed, idle_timeout_seconds=10)

    def bind(self):
        return AdminSessionAccess(self.auth, self.auth.login("owner", PASSWORD))

    def assert_cleared(self):
        self.no_session()
        for field in ("_session", "_session_hash", "_session_revision", "_last_activity"):
            self.assertIsNone(getattr(self.auth, field))


class IdlePolicyTests(unittest.TestCase):
    def test_default_and_bounds(self):
        self.assertEqual(DEFAULT_IDLE_TIMEOUT_SECONDS, 900)
        self.assertEqual(AdminSettings.from_options().idle_timeout_seconds, 900)
        for value in (1, 10, 86400):
            self.assertEqual(validate_idle_timeout_seconds(value), value)
            self.assertEqual(AdminSettings.from_options(idle_timeout_seconds=value).idle_timeout_seconds, value)
        for value in (0, -1, 86401, 1.0, "10", True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_idle_timeout_seconds(value)
            with self.assertRaises(ValueError):
                AdminSettings.from_options(idle_timeout_seconds=value)

    def test_parser_valid_and_invalid(self):
        parser = build_parser()
        self.assertIsNone(parser.parse_args([]).idle_timeout_seconds)
        self.assertEqual(parser.parse_args(["--idle-timeout-seconds", "10"]).idle_timeout_seconds, 10)
        for value in ("0", "-1", "86401", "0.5", "abc"):
            with self.subTest(value=value), patch("sys.stderr"), self.assertRaises(SystemExit):
                parser.parse_args(["--idle-timeout-seconds", value])

    def test_preview_rejects_session_setting(self):
        for flag in ("--preview", "--list-pages"):
            with patch("sys.stderr"), self.assertRaises(SystemExit):
                main([flag, "--idle-timeout-seconds", "10"])


class IdleServiceTests(ClockCase):
    def test_context_passes_timeout_to_auth(self):
        ctx = AdminContext.create(AdminSettings.from_options(
            db=self.db, branch_code="BR", idle_timeout_seconds=42))
        self.assertEqual(ctx.auth._idle_timeout_seconds, 42)
        session = ctx.auth.login("owner", PASSWORD)
        self.assertGreater(ctx.auth.idle_remaining_ms(expected_session=session), 41000)
        self.assertLessEqual(ctx.auth.idle_remaining_ms(expected_session=session), 42000)

    def test_exact_deadline_denies_before_database(self):
        access = self.bind()
        self.assertEqual(access.idle_remaining_ms(), 10000)
        self.elapsed = 109
        self.assertIs(access.require_session(), access.session)
        self.assertEqual(access.idle_remaining_ms(), 1000)
        self.elapsed = 110
        with patch("app.services.auth_service.get_connection") as conn:
            with self.assertRaises(SessionExpired):
                access.require_session()
            conn.assert_not_called()
        self.assert_cleared()

    def test_polling_queries_and_wall_clock_do_not_renew(self):
        access = self.bind()
        self.time += 86400
        for self.elapsed in (103, 106, 109):
            access.require_session()
            access.list_admin_accounts()
            self.assertEqual(access.idle_remaining_ms(), (110-self.elapsed)*1000)
        self.elapsed = 110
        with self.assertRaises(SessionExpired):
            access.idle_remaining_ms()
        self.assert_cleared()

    def test_input_renews_without_database_but_cannot_revive(self):
        access = self.bind()
        self.elapsed = 109
        with patch("app.services.auth_service.get_connection") as conn:
            self.assertIs(access.record_activity(), access.session)
            self.assertEqual(access.idle_remaining_ms(), 10000)
            self.elapsed = 119
            with self.assertRaises(SessionExpired):
                access.record_activity()
            conn.assert_not_called()
        self.assert_cleared()

    def test_stale_activity_and_logout_do_not_affect_new_login(self):
        old = self.bind()
        self.auth.logout(expected_session=old.session)
        self.elapsed = 106
        new = self.bind()
        self.elapsed = 110
        for fn in (old.record_activity, old.idle_remaining_ms, old.require_session):
            with self.assertRaises(SessionRequired):
                fn()
        self.assertFalse(self.auth.logout(expected_session=old.session))
        self.assertEqual(new.idle_remaining_ms(), 6000)
        self.assertIs(new.require_session(), new.session)

    def test_manual_logout_resets_and_failed_login_has_no_timer(self):
        self.bind()
        self.auth.logout()
        self.auth.logout()
        self.assert_cleared()
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner", WRONG)
        self.assert_cleared()
        self.elapsed = 200
        self.assertEqual(self.bind().idle_remaining_ms(), 10000)

    def test_clock_failure_and_backward_value_fail_closed(self):
        for invalid in (99, float("nan"), float("inf"), None, True):
            with self.subTest(value=invalid):
                self.elapsed = 100
                access = self.bind()
                self.elapsed = invalid
                with self.assertRaises(AuthUnavailable):
                    access.record_activity()
                self.assert_cleared()

    def test_expired_actions_rejected_before_db_or_kdf(self):
        access = self.bind()
        self.elapsed = 110
        with patch("app.services.auth_service.get_connection") as conn, \
                patch("app.services.auth_service.hash_password") as derive:
            for action in (lambda: access.register_additional_admin("extra", "Extra", NEW_PASSWORD, NEW_PASSWORD),
                           lambda: access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD),
                           lambda: access.set_admin_active(access.session.admin_id, is_active=False),
                           access.list_admin_accounts):
                with self.assertRaises(SessionRequired):
                    action()
            conn.assert_not_called()
            derive.assert_not_called()
        self.assert_cleared()

    def test_expiry_during_kdf_blocks_registration_and_password_change(self):
        for operation in ("register", "password"):
            with self.subTest(operation=operation):
                self.elapsed = 100
                access = self.bind()
                before = self.query("SELECT * FROM admin_users")
                audits = self.query("SELECT * FROM audit_logs")
                def expire_during_hash(password):
                    self.elapsed = 110
                    return hash_password(password)
                with patch("app.services.auth_service.hash_password", side_effect=expire_during_hash):
                    with self.assertRaises(SessionExpired):
                        if operation == "register":
                            access.register_additional_admin("extra", "Extra", NEW_PASSWORD, NEW_PASSWORD)
                        else:
                            access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
                self.assertEqual(self.query("SELECT * FROM admin_users"), before)
                self.assertEqual(self.query("SELECT * FROM audit_logs"), audits)
                self.assert_cleared()

    def test_expiry_during_database_validation(self):
        access = self.bind()
        original = AdminRepository.get_credential_by_id
        def delayed(repo, admin_id):
            result = original(repo, admin_id)
            self.elapsed = 110
            return result
        with patch.object(AdminRepository, "get_credential_by_id", delayed):
            with self.assertRaises(SessionExpired):
                access.require_session()
        self.assert_cleared()


@unittest.skipIf(tk is None, "Tkinter not installed")
class IdleControllerTests(ClockCase):
    def setUp(self):
        super().setUp()
        self.root = Mock()
        self.root.winfo_children.return_value = []
        self.root.after.return_value = "idle-job"
        for name, value in (("LoginFrame", FrameStub), ("AdminApplication", Mock()),
                            ("PasswordChangeDialog", Mock()), ("AdminAccountsDialog", Mock())):
            p = patch("app.gui.auth_controller." + name, value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.controller = AuthController(self.root, self.auth)

    def login(self):
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        return self.controller._session_access

    def poll(self):
        self.root.after.call_args.args[1]()

    def test_timer_uses_remaining_budget_and_returns_to_login(self):
        self.root.after.assert_not_called()
        access = self.login()
        self.assertEqual(self.root.after.call_args.args[0], 5000)
        self.elapsed = 107
        self.poll()
        self.assertEqual(self.root.after.call_args.args[0], 3000)
        self.assertIs(self.controller._session_access, access)
        self.elapsed = 110
        app = self.controller.app
        self.poll()
        app.destroy.assert_called_once()
        self.assertIn("자동 로그아웃", self.controller.login_frame.message)
        self.assertIsNone(self.controller._session_check_job)
        self.assert_cleared()

    def test_activity_then_poll_and_expired_input(self):
        access = self.login()
        self.elapsed = 109
        self.assertIsNone(self.controller._record_activity(access))
        self.elapsed = 110
        self.poll()
        self.assertIs(self.controller._session_access, access)
        self.elapsed = 119
        self.assertEqual(self.controller._record_activity(access), "break")
        self.assertIn("자동 로그아웃", self.controller.login_frame.message)
        self.assert_cleared()

    def test_expiry_closes_both_kinds_of_dialog(self):
        for name in ("open_change", "open_accounts"):
            self.elapsed = 100
            self.login()
            getattr(self.controller, name)()
            dialog = self.controller.dialog
            self.assertIsNotNone(dialog)
            dialog.destroy.reset_mock()
            self.elapsed = 110
            self.poll()
            dialog.destroy.assert_called_once()
            self.assertIsNone(self.controller.dialog)
            self.assertIsNone(self.controller._dialog_token)
            self.assert_cleared()

    def test_manual_logout_resets_timer_and_old_callbacks(self):
        old = self.login()
        timer = self.root.after.call_args.args[1]
        logout = self.AdminApplication.call_args.kwargs["on_logout"]
        logout()
        self.root.after_cancel.assert_called_once_with("idle-job")
        self.assertIn("로그아웃", self.controller.login_frame.message)
        self.assert_cleared()
        self.elapsed = 105
        new = self.login()
        self.elapsed = 108
        self.assertEqual(self.controller._record_activity(old), "break")
        timer()
        logout()
        self.assertIs(self.controller._session_access, new)
        self.assertEqual(new.idle_remaining_ms(), 7000)


class FakeWidget:
    def __init__(self, root=None):
        self.root = self if root is None else root
        self.children = []
        self.tags = ("widget", "Entry", "all")

    def _root(self):
        return self.root

    def winfo_children(self):
        return self.children

    def bindtags(self, tags=None):
        if tags is not None:
            self.tags = tags
        return self.tags


@unittest.skipIf(tk is None, "Tkinter not installed")
class TrackerTests(unittest.TestCase):
    def test_bindtags_map_stop_and_stale_callback(self):
        root = FakeWidget()
        child = FakeWidget(root)
        root.children.append(child)
        root.bind_all = Mock()
        root.bind_class = Mock(side_effect=["a", "b", "c", "d", "e", "f"])
        root.unbind_class = Mock()
        root.deletecommand = Mock()
        touch = Mock(return_value=None)
        tracker = SessionActivityTracker(root, touch)
        old = object()
        tracker.start(old)
        tag = tracker._tag
        self.assertEqual(child.tags, (tag, "widget", "Entry", "all"))
        key_callback = root.bind_class.call_args_list[0].args[2]
        key_callback(object())
        touch.assert_called_once_with(old)
        touch.reset_mock()
        new_widget = FakeWidget(root)
        root.children.append(new_widget)
        map_callback = root.bind_all.call_args.args[1]
        for _ in range(2):
            map_callback(Mock(widget=new_widget))
        self.assertEqual(new_widget.tags, (tag, "widget", "Entry", "all"))
        touch.assert_not_called()
        tracker.stop()
        self.assertEqual(new_widget.tags, ("widget", "Entry", "all"))
        self.assertEqual(root.unbind_class.call_count, 3)
        self.assertEqual(root.deletecommand.call_count, 3)
        new = object()
        tracker.start(new)
        self.assertEqual(key_callback(object()), "break")
        touch.assert_not_called()
        self.assertNotEqual(tracker._tag, tag)
        tracker.stop()
        root.bind_all.assert_called_once()


@unittest.skipIf(tk is None, "Tkinter not installed")
class RealIdleGuiTests(ClockCase):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("GUI display unavailable")
        def cleanup():
            try:
                self.root.destroy()
            except tk.TclError:
                pass
        self.addCleanup(cleanup)
        self.controller = AuthController(self.root, self.auth)

    def login(self):
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.root.update()
        return self.controller._session_access

    def test_input_inside_new_dialog_renews_then_expires(self):
        access = self.login()
        self.controller.open_change()
        self.root.update()
        dialog = self.controller.dialog
        self.assertIsNotNone(dialog)
        # New widgets, not present when tracking started, must be tagged.
        field = dialog.entries[0]
        self.assertEqual(field.bindtags()[0], self.controller._activity_tracker._tag)
        self.elapsed = 109
        field.event_generate("<ButtonPress-1>", x=2, y=2)
        self.root.update()
        self.assertEqual(access.idle_remaining_ms(), 10000)
        self.elapsed = 119
        field.event_generate("<ButtonPress-1>", x=2, y=2)
        self.root.update()
        self.assertIsNotNone(self.controller.login_frame)
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.controller.dialog)
        self.assertIsNone(self.controller._session_check_job)
        self.assert_cleared()

    def test_logout_removes_tracking_and_relogin_creates_new_tag(self):
        self.login()
        tag = self.controller._activity_tracker._tag
        self.controller.app.logout_button.invoke()
        self.root.update()
        self.assertIsNotNone(self.controller.login_frame)
        self.assertNotIn(tag, self.root.bindtags())
        self.assert_cleared()
        self.login()
        self.assertNotEqual(tag, self.controller._activity_tracker._tag)
        self.controller.close()


if __name__ == "__main__":
    unittest.main()
