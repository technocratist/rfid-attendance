"""STEP 18.8: account management and revocation through isolated SQLite DBs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.infrastructure.password_hasher import hash_password
from app.models.auth import (
    AdminAccount, AdminAccountError, AdminAccountNotFound, AdminAccountNotUsable,
    AuthUnavailable, DuplicateAdminUsername, InvalidPassword, LastActiveAdminError,
    PasswordConfirmationError, RegistrationClosed, SessionRequired,
)
from app.repositories.admin_repository import AdminRepository
from app.services.admin_session_access import AdminSessionAccess
from test_admin_login import DbCase, FrameStub, PASSWORD, NEW_PASSWORD, WRONG, tk

if tk is not None:
    from app.gui.application import AdminApplication
    from app.gui.auth_controller import AuthController
    from app.gui.admin_accounts_view import AdminAccountsDialog, account_rows, state_actions

THIRD_PASSWORD = "manager-third-password"


class AccountManagementServiceTests(DbCase):
    def setUp(self):
        super().setUp()
        self.owner = self.first()
        self.session = self.auth.login("owner", PASSWORD)
        self.access = AdminSessionAccess(self.auth, self.session)

    def add(self, username="manager", password=NEW_PASSWORD):
        return self.access.register_additional_admin(username, "Second Manager", password, password)

    def status(self, target):
        return self.query("SELECT is_active FROM admin_users WHERE admin_id=?", (target,))[0][0]

    def updates(self):
        return self.query(
            "SELECT branch_id,actor_type,admin_id,target_id,reason,before_json,after_json "
            "FROM audit_logs WHERE target_table='admin_users' AND action='UPDATE' ORDER BY rowid")

    def test_all_accounts_include_inactive_no_hash_and_no_mutation(self):
        manager = self.add()
        self.access.set_admin_active(manager.admin_id, is_active=False)
        before = self.updates()
        with patch("app.services.auth_service.get_connection", wraps=get_connection) as connect:
            accounts = self.access.list_admin_accounts()
        self.assertTrue(all(call.kwargs["read_only"] for call in connect.call_args_list))
        self.assertIsInstance(accounts, tuple)
        self.assertEqual([a.username for a in accounts], ["manager", "owner"])
        self.assertEqual([a.is_active for a in accounts], [False, True])
        self.assertTrue(all(isinstance(a, AdminAccount) and not hasattr(a, "password_hash") for a in accounts))
        self.assertNotIn(PASSWORD, repr(accounts))
        self.assertEqual(before, self.updates())
        self.assertIs(self.access.require_session(), self.session)

    def test_additional_registration_does_not_switch_login_or_reopen_signup(self):
        manager = self.add()
        self.assertTrue(manager.is_active)
        self.assertIs(self.auth.require_session(), self.session)
        self.assertEqual(self.service().login("manager", NEW_PASSWORD).admin_id, manager.admin_id)
        self.assertFalse(self.auth.can_register_first_admin())
        with self.assertRaises(RegistrationClosed):
            self.service().register_first_admin("third", "Third", THIRD_PASSWORD, THIRD_PASSWORD)
        row = self.query("SELECT admin_id,target_id,actor_type FROM audit_logs WHERE target_id=?",
                         (manager.admin_id,))[0]
        self.assertEqual(row, (self.owner.admin_id, manager.admin_id, "ADMIN"))

    def test_duplicate_inactive_username_case_insensitive(self):
        manager = self.add()
        self.access.set_admin_active(manager.admin_id, is_active=False)
        with self.assertRaises(DuplicateAdminUsername):
            self.add(" MANAGER ")
        self.assertEqual(len(self.access.list_admin_accounts()), 2)
        self.assertEqual(self.status(manager.admin_id), 0)

    def test_confirmation_required_and_no_extra_account_on_error(self):
        with self.assertRaises(PasswordConfirmationError):
            self.access.register_additional_admin("manager", "Second", NEW_PASSWORD, WRONG)
        self.assertEqual(len(self.access.list_admin_accounts()), 1)

    def test_unauthenticated_operations_rejected_before_db(self):
        self.auth.logout()
        with patch("app.services.auth_service.get_connection") as conn, \
                patch("app.services.auth_service.hash_password") as derive:
            for action in (self.access.list_admin_accounts,
                           lambda: self.access.set_admin_active(self.owner.admin_id, is_active=False),
                           lambda: self.add()):
                with self.assertRaises(SessionRequired):
                    action()
            conn.assert_not_called()
            derive.assert_not_called()

    def test_old_session_rejected_after_relogin(self):
        fresh = self.auth.login("owner", PASSWORD)
        with self.assertRaises(SessionRequired):
            self.access.list_admin_accounts()
        with self.assertRaises(SessionRequired):
            self.access.set_admin_active(self.owner.admin_id, is_active=False)
        self.assertIs(self.auth.require_session(), fresh)

    def test_disable_and_enable_updates_state_and_redacted_audit(self):
        manager = self.add()
        before_hash = self.query("SELECT password_hash FROM admin_users WHERE admin_id=?", (manager.admin_id,))[0][0]
        self.assertTrue(self.access.set_admin_active(manager.admin_id, is_active=False))
        self.assertEqual(self.status(manager.admin_id), 0)
        with self.assertRaises(InvalidPassword):
            self.service().login("manager", NEW_PASSWORD)
        self.assertTrue(self.access.set_admin_active(manager.admin_id, is_active=True))
        self.assertEqual(self.status(manager.admin_id), 1)
        self.assertEqual(self.service().login("manager", NEW_PASSWORD).admin_id, manager.admin_id)
        self.assertEqual(self.query("SELECT password_hash FROM admin_users WHERE admin_id=?", (manager.admin_id,))[0][0], before_hash)
        rows = self.updates()
        self.assertEqual(len(rows), 2)
        for row, old, new, reason in zip(rows, (1, 0), (0, 1),
                                         ("관리자 계정 비활성화", "관리자 계정 활성화")):
            self.assertEqual(row[:5], ("b", "ADMIN", self.owner.admin_id, manager.admin_id, reason))
            self.assertEqual(json.loads(row[5]), {"is_active": old, "_changed_fields": ["is_active"]})
            self.assertEqual(json.loads(row[6]), {"is_active": new, "_changed_fields": ["is_active"]})
            self.assertNotIn(before_hash, row[5] + row[6])
            self.assertNotIn(NEW_PASSWORD, row[5] + row[6])
        self.assertIs(self.access.require_session(), self.session)

    def test_idempotent_state_no_audit_or_timestamp_change(self):
        manager = self.add()
        before = self.query("SELECT * FROM admin_users WHERE admin_id=?", (manager.admin_id,))
        self.assertFalse(self.access.set_admin_active(manager.admin_id, is_active=True))
        self.assertEqual(self.query("SELECT * FROM admin_users WHERE admin_id=?", (manager.admin_id,)), before)
        self.assertEqual(self.updates(), [])
        self.assertTrue(self.access.set_admin_active(manager.admin_id, is_active=False))
        before = self.query("SELECT * FROM admin_users WHERE admin_id=?", (manager.admin_id,))
        self.assertFalse(self.access.set_admin_active(manager.admin_id, is_active=False))
        self.assertEqual(self.query("SELECT * FROM admin_users WHERE admin_id=?", (manager.admin_id,)), before)
        self.assertEqual(len(self.updates()), 1)

    def test_last_active_admin_guard(self):
        with self.assertRaises(LastActiveAdminError):
            self.access.set_admin_active(self.owner.admin_id, is_active=False)
        self.assertEqual(self.status(self.owner.admin_id), 1)
        self.assertEqual(self.updates(), [])
        self.assertIs(self.auth.require_session(), self.session)

    def test_inactive_account_does_not_count_as_last_active_backup(self):
        manager = self.add()
        self.access.set_admin_active(manager.admin_id, is_active=False)
        with self.assertRaises(LastActiveAdminError):
            self.access.set_admin_active(self.owner.admin_id, is_active=False)
        self.assertEqual(self.status(self.owner.admin_id), 1)

    def test_unusable_active_account_does_not_count_as_backup(self):
        self.write("INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active) "
                   "VALUES('legacy','legacy','unsupported','Legacy',1)")
        with self.assertRaises(LastActiveAdminError):
            self.access.set_admin_active(self.owner.admin_id, is_active=False)
        self.assertEqual(self.status(self.owner.admin_id), 1)
        self.assertEqual(self.updates(), [])

    def test_bad_username_with_valid_hash_does_not_count_as_backup(self):
        self.write("INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active) VALUES(?,?,?,?,1)",
                   ("legacy", "invalid username", hash_password(NEW_PASSWORD), "Legacy"))
        with self.assertRaises(LastActiveAdminError):
            self.access.set_admin_active(self.owner.admin_id, is_active=False)

    def test_malformed_inactive_account_cannot_be_activated(self):
        self.write("INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active) "
                   "VALUES('legacy','legacy','unsupported','Legacy',0)")
        with self.assertRaises(AdminAccountNotUsable):
            self.access.set_admin_active("legacy", is_active=True)
        self.assertEqual(self.status("legacy"), 0)
        self.assertEqual(self.updates(), [])
        self.assertIs(self.auth.require_session(), self.session)

    def test_missing_or_invalid_status_rejected_without_mutation(self):
        for target in ("missing", "", None):
            with self.assertRaises(AdminAccountNotFound):
                self.access.set_admin_active(target, is_active=True)
        for flag in (1, 0, "false", None):
            with self.assertRaises(AdminAccountError):
                self.access.set_admin_active(self.owner.admin_id, is_active=flag)
        self.assertEqual(self.updates(), [])

    def test_self_disable_audits_actor_then_revokes_session(self):
        manager = self.add()
        self.assertTrue(self.access.set_admin_active(self.owner.admin_id, is_active=False))
        self.no_session()
        self.assertEqual(self.status(self.owner.admin_id), 0)
        self.assertEqual(self.updates()[0][2:4], (self.owner.admin_id, self.owner.admin_id))
        repair = self.service()
        repair.login("manager", NEW_PASSWORD)
        repair.set_admin_active(self.owner.admin_id, is_active=True)
        self.assertEqual(self.auth.login("owner", PASSWORD).admin_id, self.owner.admin_id)
        self.assertEqual(self.status(manager.admin_id), 1)

    def test_disabled_admin_session_cannot_list_register_or_change(self):
        manager = self.add()
        other = self.service()
        bound = AdminSessionAccess(other, other.login("manager", NEW_PASSWORD))
        self.access.set_admin_active(manager.admin_id, is_active=False)
        for action in (bound.list_admin_accounts,
                       lambda: bound.set_admin_active(self.owner.admin_id, is_active=False),
                       lambda: bound.register_additional_admin("third", "Third", THIRD_PASSWORD, THIRD_PASSWORD)):
            with self.assertRaises(SessionRequired):
                action()
        self.no_session(other)
        self.assertIs(self.auth.require_session(), self.session)

    def test_disable_then_immediate_reactivate_never_resurrects_old_session(self):
        manager = self.add()
        other = self.service()
        previous = AdminSessionAccess(other, other.login("manager", NEW_PASSWORD))
        self.access.set_admin_active(manager.admin_id, is_active=False)
        self.access.set_admin_active(manager.admin_id, is_active=True)
        with self.assertRaises(SessionRequired):
            previous.require_session()
        fresh = other.login("manager", NEW_PASSWORD)
        self.assertIsNot(fresh, previous.session)
        self.assertEqual(len(self.updates()), 2)

    def test_two_admins_cross_disable_at_once_cannot_disable_both(self):
        manager = self.add()
        other = self.service()
        other_access = AdminSessionAccess(other, other.login("manager", NEW_PASSWORD))
        start = Barrier(2)
        def attempt(access, target):
            start.wait(timeout=5)
            try:
                return access.set_admin_active(target, is_active=False)
            except (SessionRequired, LastActiveAdminError):
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(attempt, self.access, manager.admin_id)
            b = pool.submit(attempt, other_access, self.owner.admin_id)
            self.assertEqual(sorted((a.result(timeout=10), b.result(timeout=10))), [False, True])
        self.assertEqual(self.query("SELECT count(*) FROM admin_users WHERE is_active=1"), [(1,)])
        self.assertEqual(len(self.updates()), 1)

    def test_two_admins_self_disable_at_once_only_one_succeeds(self):
        manager = self.add()
        other = self.service()
        other_access = AdminSessionAccess(other, other.login("manager", NEW_PASSWORD))
        start = Barrier(2)
        def attempt(access):
            start.wait(timeout=5)
            try:
                return access.set_admin_active(access.session.admin_id, is_active=False)
            except LastActiveAdminError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(attempt, self.access)
            b = pool.submit(attempt, other_access)
            self.assertEqual(sorted((a.result(timeout=10), b.result(timeout=10))), [False, True])
        self.assertEqual(self.query("SELECT count(*) FROM admin_users WHERE is_active=1"), [(1,)])

    def test_audit_failure_rolls_back_status_and_revision(self):
        manager = self.add()
        other = self.service()
        other_session = other.login("manager", NEW_PASSWORD)
        before = self.query("SELECT * FROM admin_users WHERE admin_id=?", (manager.admin_id,))
        self.write("""CREATE TRIGGER fail_status_audit BEFORE INSERT ON audit_logs
                   BEGIN SELECT RAISE(ABORT,'private detail'); END""")
        with self.assertRaises(AuthUnavailable) as exc:
            self.access.set_admin_active(manager.admin_id, is_active=False)
        self.assertNotIn("private detail", str(exc.exception))
        self.assertEqual(self.query("SELECT * FROM admin_users WHERE admin_id=?", (manager.admin_id,)), before)
        self.assertEqual(self.updates(), [])
        self.no_session()
        self.assertIs(other.require_session(), other_session)

    def test_list_rechecks_session_before_returning_data(self):
        manager = self.add()
        other = self.service()
        other.login("manager", NEW_PASSWORD)
        original = AdminRepository.list_accounts
        changed = False
        def during_list(repo, *args, **kwargs):
            nonlocal changed
            rows = original(repo, *args, **kwargs)
            if not changed:
                changed = True
                other.set_admin_active(self.owner.admin_id, is_active=False)
            return rows
        with patch.object(AdminRepository, "list_accounts", during_list):
            with self.assertRaises(SessionRequired):
                self.access.list_admin_accounts()
        self.no_session()
        self.assertEqual(self.status(manager.admin_id), 1)

    def test_add_does_not_reset_throttle_or_change_schema(self):
        with self.assertRaises(InvalidPassword):
            self.service().login("owner", WRONG)
        before = self.throttle()
        self.add()
        self.assertEqual(self.throttle(), before)
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])


@unittest.skipIf(tk is None, "Tkinter not installed")
class AccountManagementControllerTests(DbCase):
    def setUp(self):
        super().setUp()
        self.owner = self.first()
        root = Mock()
        root.winfo_children.return_value = []
        root.after.return_value = "session"
        for name, value in (("LoginFrame", FrameStub), ("AdminApplication", Mock()),
                            ("AdminAccountsDialog", Mock())):
            p = patch("app.gui.auth_controller." + name, value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.controller = AuthController(root, self.auth)

    def open(self):
        self.controller.submit_login("owner", PASSWORD)
        self.controller.open_accounts()
        return self.AdminAccountsDialog.call_args.kwargs

    def test_no_login_no_manager_dialog(self):
        self.controller.open_accounts()
        self.AdminAccountsDialog.assert_not_called()

    def test_header_callback_load_and_register(self):
        self.controller.submit_login("owner", PASSWORD)
        self.AdminApplication.call_args.kwargs["on_manage_accounts"]()
        calls = self.AdminAccountsDialog.call_args.kwargs
        self.assertEqual(len(calls["on_list"]()), 1)
        self.assertIsInstance(calls["on_register"]("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD), AdminAccount)
        self.assertEqual(len(calls["on_list"]()), 2)
        self.assertIsNotNone(self.controller.app)
        self.controller.dialog.refresh.assert_called_once()

    def test_self_disable_returns_login_and_destroys_dialog(self):
        callbacks = self.open()
        callbacks["on_register"]("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        modal = self.controller.dialog
        app = self.controller.app
        self.assertIsNone(callbacks["on_set_active"](self.owner.admin_id, False))
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.controller.dialog)
        modal.destroy.assert_called_once()
        app.destroy.assert_called_once()
        self.assertIn("비활성화", self.controller.login_frame.message)
        self.no_session()

    def test_last_active_rejected_without_logout(self):
        callbacks = self.open()
        self.assertIsInstance(callbacks["on_set_active"](self.owner.admin_id, False), LastActiveAdminError)
        self.auth.require_session()
        self.assertIsNotNone(self.controller.dialog)

    def test_stale_modal_callbacks_do_not_use_new_login(self):
        old = self.open()
        self.controller.show_login()
        new = self.open()
        self.assertIsInstance(old["on_list"](), SessionRequired)
        self.assertIsInstance(old["on_register"]("other", "Other", NEW_PASSWORD, NEW_PASSWORD), SessionRequired)
        self.assertIsInstance(old["on_set_active"](self.owner.admin_id, False), SessionRequired)
        self.assertEqual(len(new["on_list"]()), 1)
        self.auth.require_session()

    def test_revoked_actor_returns_to_login_on_refresh(self):
        callbacks = self.open()
        manager = callbacks["on_register"]("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        other = self.service()
        other.login("manager", NEW_PASSWORD)
        other.set_admin_active(self.owner.admin_id, is_active=False)
        self.assertIsNone(callbacks["on_list"]())
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.controller.dialog)
        self.no_session()
        self.assertEqual(other.require_session().admin_id, manager.admin_id)

    def test_unexpected_error_sanitized_and_fails_closed(self):
        callbacks = self.open()
        with patch.object(self.auth, "list_admin_accounts", side_effect=TypeError("PRIVATE")):
            self.assertIsNone(callbacks["on_list"]())
        self.assertNotIn("PRIVATE", self.controller.login_frame.message)
        self.assertIsNone(self.controller.dialog)
        self.no_session()


@unittest.skipIf(tk is None, "Tkinter not installed")
class AccountManagementViewTests(unittest.TestCase):
    def test_state_action_policy(self):
        active = AdminAccount("a", "admin", "A", True, 1, 1)
        inactive = AdminAccount("b", "other", "B", False, 1, 1)
        self.assertEqual(state_actions(None, 2), (False, False))
        self.assertEqual(state_actions(active, 1), (False, False))
        self.assertEqual(state_actions(active, 2), (False, True))
        self.assertEqual(state_actions(inactive, 1), (True, False))

    def test_rows_use_internal_id_and_mark_own_account(self):
        account = AdminAccount("stable-id", "owner", "Same name", True, 0, 0)
        rows = account_rows([account], "stable-id")
        self.assertEqual(rows[0][0], "stable-id")
        self.assertIn("본인", rows[0][1][2])
        self.assertEqual(rows[0][1][3], "1970-01-01 09:00")

    def test_header_action_requires_authorization(self):
        app = Mock()
        app._require_access.side_effect = SessionRequired("login required")
        self.assertFalse(AdminApplication.open_account_management(app))
        app.on_manage_accounts.assert_not_called()


@unittest.skipIf(tk is None, "Tkinter not installed")
class AccountManagementRealGuiTests(DbCase):
    def setUp(self):
        super().setUp()

        try:
            self.root = tk.Tk()

        except tk.TclError as exc:
            self.skipTest(
                "No graphical display: " + str(exc)
            )

        self.addCleanup(self.root.destroy)

        self.owner = self.first()

        self.controller = AuthController(
            self.root,
            self.auth
        )

        # 로그인 화면 렌더링
        self.root.update_idletasks()
        self.root.update()

        # 관리자 로그인
        result = self.controller.submit_login(
            "owner",
            PASSWORD
        )

        self.assertIsNone(result)
        self.assertIsNotNone(self.controller.app)

        # 관리자 메인 윈도우 렌더링
        self.root.update_idletasks()
        self.root.update()

        # 관리자 계정 관리 창 실행
        self.controller.app.accounts_button.invoke()

        self.root.update_idletasks()
        self.root.update()

        self.dialog = self.controller.dialog

        self.assertIsNotNone(
            self.dialog,
            "Admin accounts dialog was not opened"
        )

        self.assertTrue(self.dialog.winfo_exists())

    def register_manager(self):
        for field, value in zip(self.dialog.fields.values(), ("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)):
            field.insert(0, value)
        self.dialog.register_button.invoke()
        self.root.update()
        manager = next(a for a in self.auth.list_admin_accounts() if a.username == "manager")
        return manager.admin_id

    def select(self, admin_id):
        self.dialog.table.tree.selection_set(admin_id)
        self.dialog._update_controls()
        self.root.update()

    def test_list_registration_enable_disable_and_last_guard(self):
        self.select(self.owner.admin_id)
        self.assertTrue(self.dialog.disable_button.instate(["disabled"]))
        target = self.register_manager()
        self.assertEqual(len(self.dialog.table.tree.get_children()), 2)
        self.select(target)
        with patch("app.gui.admin_accounts_view.confirm_save", return_value=True):
            self.dialog.disable_button.invoke()
            self.root.update()
            self.assertTrue(self.dialog.enable_button.instate(["!disabled"]))
            self.dialog.enable_button.invoke()
            self.root.update()
        self.assertTrue(self.dialog.disable_button.instate(["!disabled"]))
        self.assertEqual(self.dialog.fields["password"].get(), "")
        self.assertEqual(self.dialog.fields["confirmation"].get(), "")

    def test_self_disable_closes_management_and_returns_login(self):
        self.register_manager()
        self.select(self.owner.admin_id)
        with patch("app.gui.admin_accounts_view.confirm_save", return_value=True):
            self.dialog.disable_button.invoke()
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(self.dialog.winfo_exists())
        self.assertIsNotNone(self.controller.login_frame)

    def test_cancel_does_not_change_target(self):
        target = self.register_manager()
        self.select(target)
        with patch("app.gui.admin_accounts_view.confirm_save", return_value=False):
            self.dialog.disable_button.invoke()
        self.assertTrue(next(a for a in self.auth.list_admin_accounts() if a.admin_id == target).is_active)


if __name__ == "__main__":
    unittest.main()
