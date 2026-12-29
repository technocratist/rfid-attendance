"""STEP 18.7: self-service password change, transaction/race/GUI coverage.

All SQLite databases are isolated temporary fixtures; no real accounts touched.
"""
from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.infrastructure.password_hasher import hash_password, verify_password
from app.models.auth import (AuthThrottle, AuthUnavailable, InvalidPassword,
                             LoginLocked, MAX_FAILURES, LOCK_SECONDS,
                             PasswordConfirmationError, PasswordPolicyError,
                             SessionRequired)
from app.services.admin_session_access import AdminSessionAccess
from test_admin_login import DbCase, FrameStub, PASSWORD, NEW_PASSWORD, WRONG, tk

if tk is not None:
    from app.gui.auth_controller import AuthController
    from app.gui.auth_views import PasswordChangeDialog

THIRD_PASSWORD = "third-credential-2026"
VERIFY = "app.services.auth_service.verify_password"
HASH = "app.services.auth_service.hash_password"


class PasswordChangeServiceTests(DbCase):
    def setUp(self):
        super().setUp()
        self.owner = self.first()
        self.session = self.auth.login("owner", PASSWORD)
        self.access = AdminSessionAccess(self.auth, self.session)

    def account(self):
        return self.query(
            "SELECT admin_id,username,display_name,is_active,created_at,updated_at,password_hash "
            "FROM admin_users WHERE admin_id=?", (self.owner.admin_id,))[0]

    def changes(self):
        return self.query(
            "SELECT branch_id,actor_type,admin_id,target_table,target_id,action,reason,before_json,after_json "
            "FROM audit_logs WHERE action='UPDATE'")

    def test_change_only_own_account_fresh_salt_and_audit(self):
        second = self.second()
        other = self.service()
        other.login("manager", NEW_PASSWORD)
        self.write("UPDATE admin_users SET updated_at=1 WHERE admin_id=?", (self.owner.admin_id,))
        before = self.account()
        other_before = self.query("SELECT * FROM admin_users WHERE admin_id=?", (second.admin_id,))
        self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        after = self.account()
        self.assertEqual(before[:5], after[:5])
        self.assertGreater(after[5], before[5])
        self.assertNotEqual(before[6].split("$")[-2], after[6].split("$")[-2])
        self.assertTrue(verify_password(NEW_PASSWORD, after[6]))
        self.assertFalse(verify_password(PASSWORD, after[6]))
        self.assertEqual(other_before, self.query("SELECT * FROM admin_users WHERE admin_id=?", (second.admin_id,)))
        self.assertEqual(other.require_session().admin_id, second.admin_id)
        self.no_session()
        rows = self.changes()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][:7], ("b", "ADMIN", self.owner.admin_id, "admin_users",
                                       self.owner.admin_id, "UPDATE", "관리자 비밀번호 변경"))
        payload = rows[0][7] + rows[0][8]
        for secret in (PASSWORD, NEW_PASSWORD, before[6], after[6],
                       before[6].split("$")[-1], after[6].split("$")[-1]):
            self.assertNotIn(secret, payload)
        self.assertEqual(json.loads(rows[0][7]), {"is_active": 1, "_changed_fields": ["password_hash"]})
        self.assertEqual(json.loads(rows[0][8]), {"is_active": 1, "_changed_fields": ["password_hash"]})
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner", PASSWORD)
        self.assertEqual(self.auth.login("owner", NEW_PASSWORD).admin_id, self.owner.admin_id)

    def test_confirmation_mismatch_no_kdf_or_write(self):
        before = self.account()
        with patch(VERIFY) as verify, patch(HASH) as derive:
            for confirmation in (WRONG, "", None):
                with self.subTest(confirmation=confirmation is None):
                    with self.assertRaises(PasswordConfirmationError):
                        self.access.change_password(PASSWORD, NEW_PASSWORD, confirmation)
            verify.assert_not_called()
            derive.assert_not_called()
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.assertIs(self.access.require_session(), self.session)

    def test_policy_rejections_no_kdf(self):
        before = self.account()
        with patch(VERIFY) as verify, patch(HASH) as derive:
            for new in ("short", " " * 15, "x" * 129, "\ud800" + "x" * 15):
                with self.assertRaises(PasswordPolicyError):
                    self.access.change_password(PASSWORD, new, new)
            verify.assert_not_called()
            derive.assert_not_called()
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])

    def test_current_wrong_persists_failure_without_deriving_new_hash(self):
        before = self.account()
        with patch(HASH) as derive:
            with self.assertRaises(InvalidPassword):
                self.access.change_password(WRONG, NEW_PASSWORD, NEW_PASSWORD)
            derive.assert_not_called()
        self.assertEqual(self.throttle()["failures"], 1)
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.assertIs(self.access.require_session(), self.session)

    def test_same_password_not_rehashed(self):
        before = self.account()
        with patch(HASH) as derive:
            with self.assertRaises(PasswordPolicyError):
                self.access.change_password(PASSWORD, PASSWORD, PASSWORD)
            derive.assert_not_called()
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])

    def test_normalized_same_password_and_exact_confirmation(self):
        composed = "Café-credential-2026"
        decomposed = "Cafe\u0301-credential-2026"
        self.access.change_password(PASSWORD, composed, composed)
        access = AdminSessionAccess(self.auth, self.auth.login("owner", decomposed))
        before = self.account()
        with patch(HASH) as derive:
            with self.assertRaises(PasswordConfirmationError):
                access.change_password(composed, decomposed, composed)
            with self.assertRaises(PasswordPolicyError):
                access.change_password(composed, decomposed, decomposed)
            derive.assert_not_called()
        self.assertEqual(self.account(), before)

    def test_valid_maximum_length_and_significant_spaces(self):
        new = " " + "p" * 126 + " "
        self.access.change_password(PASSWORD, new, new)
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner", new.strip())
        self.auth.login("owner", new)

    def test_no_session_rejected_before_verification_or_derivation(self):
        self.auth.logout()
        with patch(VERIFY) as verify, patch(HASH) as derive:
            with self.assertRaises(SessionRequired):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
            verify.assert_not_called()
            derive.assert_not_called()
        self.assertEqual(self.changes(), [])

    def test_old_bound_access_cannot_change_after_relogin(self):
        fresh = self.auth.login("owner", PASSWORD)
        with patch(VERIFY) as verify, patch(HASH) as derive:
            with self.assertRaises(SessionRequired):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
            verify.assert_not_called()
            derive.assert_not_called()
        self.assertIs(self.auth.require_session(), fresh)

    def test_both_kdfs_run_without_sqlite_write_lock(self):
        steps = []
        def writable_now():
            with closing(get_connection(self.db)) as connection:
                connection.execute("PRAGMA busy_timeout=0")
                connection.execute("BEGIN IMMEDIATE")
                connection.rollback()
        def verify(current, stored):
            writable_now()
            steps.append("verify")
            return verify_password(current, stored)
        def derive(new):
            writable_now()
            steps.append("derive")
            return hash_password(new)
        with patch(VERIFY, side_effect=verify), patch(HASH, side_effect=derive):
            self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertEqual(steps, ["verify", "derive"])
        self.assertEqual(len(self.changes()), 1)

    def test_locked_attempt_skips_both_kdfs(self):
        before = self.account()
        with self.auth._connection(write=True) as repo:
            repo.set_throttle(AuthThrottle(MAX_FAILURES, self.time + LOCK_SECONDS))
        with patch(VERIFY) as verify, patch(HASH) as derive:
            with self.assertRaises(LoginLocked):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
            verify.assert_not_called()
            derive.assert_not_called()
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])

    def test_concurrent_lock_during_kdf_blocks_change(self):
        before = self.account()
        def derive(new):
            with self.service()._connection(write=True) as repo:
                repo.set_throttle(AuthThrottle(MAX_FAILURES, self.time + LOCK_SECONDS))
            return hash_password(new)
        with patch(HASH, side_effect=derive):
            with self.assertRaises(LoginLocked):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.throttle()["failures"], MAX_FAILURES)
        self.assertIs(self.auth.require_session(), self.session)

    def test_wrong_current_uses_shared_limiter_and_success_resets(self):
        for _ in range(MAX_FAILURES - 1):
            with self.assertRaises(InvalidPassword):
                self.access.change_password(WRONG, NEW_PASSWORD, NEW_PASSWORD)
        with self.assertRaises(LoginLocked):
            self.access.change_password(WRONG, NEW_PASSWORD, NEW_PASSWORD)
        with self.assertRaises(LoginLocked):
            self.service().login("owner", PASSWORD)
        self.time += LOCK_SECONDS + 1
        self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertIsNone(self.throttle())

    def test_concurrent_password_change_cannot_be_overwritten(self):
        other = self.service()
        other.login("owner", PASSWORD)
        def derive(new):
            if new == NEW_PASSWORD:
                other.change_password(PASSWORD, THIRD_PASSWORD, THIRD_PASSWORD)
            return hash_password(new)
        with patch(HASH, side_effect=derive):
            with self.assertRaises(SessionRequired):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.no_session()
        self.assertTrue(verify_password(THIRD_PASSWORD, self.account()[6]))
        self.assertEqual(len(self.changes()), 1)

    def test_deactivation_during_kdf_blocks_change(self):
        before = self.account()
        def derive(new):
            self.write("UPDATE admin_users SET is_active=0 WHERE admin_id=?", (self.owner.admin_id,))
            return hash_password(new)
        with patch(HASH, side_effect=derive):
            with self.assertRaises(SessionRequired):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.no_session()
        self.assertEqual(self.account()[6], before[6])
        self.assertEqual(self.changes(), [])

    def test_relogin_during_kdf_does_not_revoke_new_session(self):
        new_sessions = []
        before = self.account()
        def derive(new):
            new_sessions.append(self.auth.login("owner", PASSWORD))
            return hash_password(new)
        with patch(HASH, side_effect=derive):
            with self.assertRaises(SessionRequired):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertIs(self.auth.require_session(), new_sessions[0])
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])

    def test_audit_failure_rolls_back_credential_and_revokes_session(self):
        before = self.account()
        self.write("""CREATE TRIGGER fail_password_audit BEFORE INSERT ON audit_logs
                   BEGIN SELECT RAISE(ABORT,'private failure text'); END""")
        with self.assertRaises(AuthUnavailable) as exc:
            self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertNotIn("private failure text", str(exc.exception))
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.no_session()
        self.auth.login("owner", PASSWORD)

    def test_limiter_reset_failure_rolls_back_hash_and_audit(self):
        with self.assertRaises(InvalidPassword):
            self.access.change_password(WRONG, NEW_PASSWORD, NEW_PASSWORD)
        before = self.account()
        counter = self.throttle()
        self.write("""CREATE TRIGGER fail_password_reset BEFORE DELETE ON app_settings
                   BEGIN SELECT RAISE(ABORT,'private failure'); END""")
        with self.assertRaises(AuthUnavailable):
            self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.throttle(), counter)
        self.no_session()

    def test_kdf_error_revokes_session_and_no_write(self):
        before = self.account()
        with patch(HASH, side_effect=AuthUnavailable("해싱 실패")):
            with self.assertRaises(AuthUnavailable):
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.no_session()

    def test_unexpected_error_is_sanitized_and_revokes(self):
        before = self.account()
        with patch(VERIFY, side_effect=TypeError("PRIVATE " + PASSWORD)):
            with self.assertRaises(AuthUnavailable) as exc:
                self.access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertNotIn("PRIVATE", str(exc.exception))
        self.assertNotIn(PASSWORD, str(exc.exception))
        self.assertEqual(self.account(), before)
        self.assertEqual(self.changes(), [])
        self.no_session()


@unittest.skipIf(tk is None, "Tkinter not installed")
class PasswordChangeControllerTests(DbCase):
    def setUp(self):
        super().setUp()
        self.first()
        root = Mock()
        root.winfo_children.return_value = []
        root.after.return_value = "session"
        for name, value in (("LoginFrame", FrameStub), ("AdminApplication", Mock()),
                            ("PasswordChangeDialog", Mock())):
            p = patch("app.gui.auth_controller." + name, value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.controller = AuthController(root, self.auth)
        self.controller.submit_login("owner", PASSWORD)
        self.controller.open_change()
        self.submit = self.PasswordChangeDialog.call_args.args[2]

    def test_mismatch_keeps_dialog_and_authenticated_session(self):
        self.assertIsInstance(self.submit(PASSWORD, NEW_PASSWORD, WRONG), PasswordConfirmationError)
        self.assertIsNotNone(self.controller.dialog)
        self.assertIsNotNone(self.controller.app)
        self.auth.require_session()

    def test_wrong_current_returns_typed_form_error(self):
        self.assertIsInstance(self.submit(WRONG, NEW_PASSWORD, NEW_PASSWORD), InvalidPassword)
        self.assertIsNotNone(self.controller.app)
        self.auth.require_session()

    def test_success_destroys_dialog_app_and_session(self):
        dialog = self.controller.dialog
        app = self.controller.app
        self.assertIsNone(self.submit(PASSWORD, NEW_PASSWORD, NEW_PASSWORD))
        dialog.destroy.assert_called_once()
        app.destroy.assert_called_once()
        self.assertIsNone(self.controller.app)
        self.assertIn("변경이 완료", self.controller.login_frame.message)
        self.no_session()

    def test_stale_callback_does_not_use_new_dialog(self):
        old = self.submit
        self.controller.dialog.winfo_exists.return_value = False
        self.controller.open_change()
        with patch.object(self.auth, "change_password") as change:
            self.assertIsInstance(old(PASSWORD, NEW_PASSWORD, NEW_PASSWORD), SessionRequired)
            change.assert_not_called()

    def test_unexpected_service_error_returns_to_login_without_raw_message(self):
        with patch.object(self.auth, "change_password", side_effect=TypeError("PRIVATE SECRET")):
            self.assertIsNone(self.submit(PASSWORD, NEW_PASSWORD, NEW_PASSWORD))
        self.assertIsNone(self.controller.app)
        self.assertNotIn("PRIVATE", self.controller.login_frame.message)
        self.no_session()


@unittest.skipIf(tk is None, "Tkinter not installed")
class PasswordChangeViewUnitTests(unittest.TestCase):
    def dialog(self):
        view = Mock()
        view.entries = [Mock(), Mock(), Mock()]
        view._masks = ["•"] * 3
        for field, value in zip(view.entries, (PASSWORD, NEW_PASSWORD, NEW_PASSWORD)):
            field.get.return_value = value
        view.save_button.instate.return_value = False
        view._is_alive.return_value = True
        view._clear_secrets.side_effect = lambda: PasswordChangeDialog._clear_secrets(view)
        view._show_error.side_effect = lambda error: None
        return view

    def test_submit_clears_and_remasks_before_sending_confirmation(self):
        view = self.dialog()
        def submit(current, new, confirmation):
            self.assertEqual((current, new, confirmation), (PASSWORD, NEW_PASSWORD, NEW_PASSWORD))
            for field in view.entries:
                field.configure.assert_called_with(show="•")
                field.delete.assert_called_once_with(0, "end")
            view.show_password.set.assert_called_with(False)
            self.assertIn(unittest.mock.call(["disabled"]), view.save_button.state.call_args_list)
            return PasswordPolicyError("정책 오류")
        view.on_submit.side_effect = submit
        PasswordChangeDialog.submit(view)
        view.on_submit.assert_called_once()
        view.save_button.state.assert_called_with(["!disabled"])

    def test_empty_current_not_submitted(self):
        view = self.dialog()
        view.entries[0].get.return_value = ""
        PasswordChangeDialog.submit(view)
        view.on_submit.assert_not_called()
        self.assertIsInstance(view._show_error.call_args.args[0], InvalidPassword)

    def test_uncertain_callback_cannot_report_success_or_retry(self):
        view = self.dialog()
        view.on_submit.side_effect = RuntimeError("PRIVATE")
        PasswordChangeDialog.submit(view)
        self.assertNotIn("PRIVATE", view.status.configure.call_args.kwargs["text"])
        view.save_button.state.assert_called_once_with(["disabled"])
        view.reveal_button.state.assert_called_once_with(["disabled"])

    def test_destroyed_dialog_is_not_updated_after_success(self):
        view = self.dialog()
        view.on_submit.return_value = None
        view._is_alive.return_value = False
        PasswordChangeDialog.submit(view)
        view.status.configure.assert_not_called()
        view.save_button.state.assert_called_once_with(["disabled"])


@unittest.skipIf(tk is None, "Tkinter not installed")
class PasswordChangeRealGuiTests(DbCase):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.addCleanup(self.root.destroy)
        self.first()
        self.controller = AuthController(self.root, self.auth)
        self.controller.submit_login("owner", PASSWORD)
        self.controller.open_change()
        self.dialog = self.controller.dialog
        self.root.update()

    def fill(self, current, new, confirm):
        for field, value in zip(self.dialog.entries, (current, new, confirm)):
            field.insert(0, value)

    def test_reveal_remask_and_cancel_no_change(self):
        self.fill(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.assertTrue(all(field.cget("show") for field in self.dialog.entries))
        self.dialog.reveal_button.invoke()
        self.assertTrue(all(not field.cget("show") for field in self.dialog.entries))
        self.dialog.reveal_button.invoke()
        self.assertTrue(all(field.cget("show") for field in self.dialog.entries))
        self.dialog.cancel_button.invoke()
        self.root.update()
        self.assertFalse(self.dialog.winfo_exists())
        self.assertIsNotNone(self.controller.app)
        self.auth.require_session()

    def test_wrong_current_then_success_relogin(self):
        self.fill(WRONG, NEW_PASSWORD, NEW_PASSWORD)
        self.dialog.save_button.invoke()
        self.root.update()
        self.assertTrue(self.dialog.winfo_exists())
        self.assertIn("현재 비밀번호", self.dialog.status.cget("text"))
        self.assertEqual([field.get() for field in self.dialog.entries], ["", "", ""])
        self.fill(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.dialog.save_button.invoke()
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(self.dialog.winfo_exists())
        self.assertIn("변경이 완료", self.controller.login_frame.status.cget("text"))
        self.no_session()
        self.controller.submit_login("owner", NEW_PASSWORD)
        self.assertIsNotNone(self.controller.app)


if __name__ == "__main__":
    unittest.main()
