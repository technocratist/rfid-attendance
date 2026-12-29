"""STEP 18.10: v2 authentication audit, persistent lockout, and safe logout.

Every test uses a temporary DB created from the existing schema_v2.sql.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.models.auth import (AuthUnavailable, InvalidPassword, LoginLocked,
                             SessionExpired, SessionRequired, ADMIN, SUPER_ADMIN)
from app.repositories.admin_repository import THROTTLE_KEY
from app.services.auth_audit import AUTH_TARGET, UNKNOWN_TARGET
from app.services.auth_service import AuthService
from test_admin_roles_v2 import Base
from test_admin_login import PASSWORD, NEW_PASSWORD, WRONG, FrameStub, tk


class AuthAuditFixture(Base):
    def setUp(self):
        self.now = 1800000000
        super().setUp()
        self.owner = self.first()

    def service(self):
        return AuthService(self.db, "BR", now=lambda: self.now,
                           monotonic=lambda: self.elapsed, idle_timeout_seconds=10,
                           require_role_schema=True)

    def events(self):
        rows = self.query(
            "SELECT action,actor_type,admin_id,target_id,after_json,reason "
            "FROM audit_logs WHERE target_table=? ORDER BY rowid", (AUTH_TARGET,))
        return [(action, actor, admin_id, target, json.loads(detail), reason)
                for action, actor, admin_id, target, detail, reason in rows]

    def actions(self):
        return [row[0] for row in self.events()]

    def throttle(self):
        rows = self.query("SELECT value_json FROM app_settings WHERE setting_key=?", (THROTTLE_KEY,))
        return json.loads(rows[0][0]) if rows else {"failures": 0, "locked_until": 0}

    def expect_no_session(self, service=None):
        with self.assertRaises(SessionRequired):
            (service or self.auth).require_session()

class AuthAuditCase(AuthAuditFixture):
    def test_success_resets_failure_and_manual_logout_correlates(self):
        with self.assertRaises(InvalidPassword):
            self.auth.login("OWNER", WRONG)
        session = self.auth.login("owner", PASSWORD)
        self.assertEqual(self.throttle(), {"failures": 0, "locked_until": 0})
        self.assertTrue(self.auth.logout(expected_session=session))
        self.assertTrue(self.auth.logout())  # no duplicate terminal event
        failed, success, end = self.events()
        self.assertEqual(failed[:4], ("LOGIN_FAILED", "SYSTEM", None, self.owner.admin_id))
        self.assertEqual(success[:4], ("LOGIN_SUCCESS", "ADMIN", self.owner.admin_id, self.owner.admin_id))
        self.assertEqual(end[:4], ("LOGOUT", "ADMIN", self.owner.admin_id, self.owner.admin_id))
        self.assertEqual(success[4]["session_id"], end[4]["session_id"])
        self.assertEqual(success[4]["session_id"], session.audit_session_id)
        self.assertEqual(end[5], "MANUAL")
        self.expect_no_session()

    def test_global_lock_persists_across_process_instances_and_expiry(self):
        access = self.bind()
        manager = self.second(access)
        self.auth.logout()
        for username in ("owner", "manager", "unknown", "owner"):
            with self.assertRaises(InvalidPassword):
                self.service().login(username, WRONG)
        with self.assertRaises(LoginLocked) as locked:
            self.service().login("manager", WRONG)
        self.assertEqual(locked.exception.seconds, 300)
        until = self.now + 300
        self.assertEqual(self.throttle(), {"failures": 5, "locked_until": until})
        self.now += 10
        with patch("app.services.auth_service.verify_password") as verify:
            with self.assertRaises(LoginLocked) as blocked:
                self.service().login("owner", PASSWORD)
            self.assertEqual(blocked.exception.seconds, 290)
            verify.assert_not_called()
        self.assertEqual(self.throttle()["locked_until"], until)
        self.assertEqual(self.actions().count("LOGIN_FAILED"), 5)
        self.assertEqual(self.actions().count("LOGIN_LOCKED"), 1)
        self.assertEqual(self.actions().count("LOGIN_BLOCKED"), 1)
        self.now = until
        self.assertEqual(self.service().login("manager", NEW_PASSWORD).admin_id, manager.admin_id)
        self.assertEqual(self.throttle(), {"failures": 0, "locked_until": 0})

    def test_lock_expiry_wrong_password_starts_new_counter(self):
        for _ in range(4):
            with self.assertRaises(InvalidPassword):
                self.auth.login("owner", WRONG)
        with self.assertRaises(LoginLocked):
            self.auth.login("owner", WRONG)
        self.now += 300
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner", WRONG)
        self.assertEqual(self.throttle(), {"failures": 1, "locked_until": 0})
        self.assertEqual(self.actions().count("LOGIN_LOCKED"), 1)

    def test_unknown_inactive_and_deleted_account_are_system_targets(self):
        access = self.bind()
        inactive = self.second(access, "inactive")
        deleted = self.second(access, "deleted")
        access.set_admin_active(inactive.admin_id, is_active=False)
        access.delete_admin_account(deleted.admin_id)
        self.auth.logout()
        for username, target in (("inactive", inactive.admin_id), ("deleted", deleted.admin_id),
                                 ("not-real-123", UNKNOWN_TARGET), ("invalid\ninput", UNKNOWN_TARGET)):
            with self.subTest(username=username):
                with self.assertRaises(InvalidPassword):
                    self.service().login(username, NEW_PASSWORD)
                self.assertEqual(self.events()[-1][:4], ("LOGIN_FAILED", "SYSTEM", None, target))
        raw = str(self.events())
        stored = self.query("SELECT password_hash FROM admin_users")
        for secret in (PASSWORD, WRONG, NEW_PASSWORD, "not-real-123", "invalid\ninput",
                       *(row[0] for row in stored)):
            self.assertNotIn(secret, raw)
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])

    def test_v2_old_fixed_admin_api_obeys_same_policy(self):
        # Use a different v2 fixture owner to validate one-argument compatibility.
        access = self.bind()
        admin = access.register_additional_admin("admin", "Second", NEW_PASSWORD, NEW_PASSWORD)
        access.set_admin_active(admin.admin_id, is_active=False)
        self.auth.logout()
        with self.assertRaises(InvalidPassword):
            self.auth.login(NEW_PASSWORD)
        self.assertEqual(self.events()[-1][:4], ("LOGIN_FAILED", "SYSTEM", None, admin.admin_id))
        self.assertEqual(self.throttle()["failures"], 1)

    def test_simultaneous_attempts_cannot_bypass_global_limit(self):
        def attempt(_):
            try:
                self.service().login("owner", WRONG)
            except (InvalidPassword, LoginLocked):
                return "denied"
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(attempt, range(8))), ["denied"] * 8)
        self.assertEqual(self.actions().count("LOGIN_FAILED"), 5)
        self.assertEqual(self.actions().count("LOGIN_LOCKED"), 1)
        self.assertEqual(self.actions().count("LOGIN_BLOCKED"), 3)
        self.assertEqual(self.throttle()["failures"], 5)

    def test_audit_insert_failure_refuses_login_and_rolls_back_limiter(self):
        with self.assertRaises(InvalidPassword):
            self.auth.login("owner", WRONG)
        self.write("""CREATE TRIGGER deny_login_audit BEFORE INSERT ON audit_logs
          WHEN NEW.target_table='admin_auth' BEGIN SELECT RAISE(ABORT,'test'); END""")
        for password in (PASSWORD, WRONG):
            with self.assertRaises(AuthUnavailable):
                self.auth.login("owner", password)
            self.expect_no_session()
            self.assertEqual(self.throttle()["failures"], 1)
        self.assertEqual(self.actions(), ["LOGIN_FAILED"])
        self.write("DROP TRIGGER deny_login_audit")
        self.auth.login("owner", PASSWORD)
        self.assertEqual(self.throttle()["failures"], 0)

    def test_invalid_idle_clock_does_not_audit_login_success(self):
        self.elapsed = float("nan")
        with self.assertRaises(AuthUnavailable):
            self.auth.login("owner", PASSWORD)
        self.expect_no_session()
        self.assertEqual(self.actions(), [])

    def test_expired_session_logs_once_and_cannot_be_revived(self):
        access = self.bind()
        self.elapsed = 110
        with self.assertRaises(SessionExpired):
            access.record_activity()
        self.expect_no_session()
        self.auth.logout()
        self.assertEqual(self.actions(), ["LOGIN_SUCCESS", "SESSION_EXPIRED"])
        end = self.events()[-1]
        self.assertEqual(end[:4], ("SESSION_EXPIRED", "SYSTEM", None, self.owner.admin_id))
        self.assertEqual(end[5], "IDLE_TIMEOUT")
        self.assertEqual(end[4]["session_id"], access.session.audit_session_id)

    def test_expiry_during_write_defers_until_transaction_is_closed(self):
        access = self.bind()
        with self.assertRaises(SessionExpired):
            with self.auth._connection(write=True) as repo:
                self.elapsed = 110
                self.auth._assert_current(repo, expected_session=access.session)
        self.expect_no_session()
        self.assertEqual(self.actions(), ["LOGIN_SUCCESS", "SESSION_EXPIRED"])
        self.assertFalse(self.auth.last_logout_audit_failed)

    def test_relogin_and_old_callback_does_not_log_second_session_end(self):
        first = self.auth.login("owner", PASSWORD)
        second = self.auth.login("owner", PASSWORD)
        self.assertNotEqual(first.audit_session_id, second.audit_session_id)
        self.assertFalse(self.auth.logout(expected_session=first))
        self.assertIs(self.auth.require_session(), second)
        self.assertEqual(self.actions(), ["LOGIN_SUCCESS", "LOGOUT", "LOGIN_SUCCESS"])
        self.assertEqual(self.events()[1][5], "RELOGIN")
        self.auth.logout(reason="APP_CLOSED")
        self.assertEqual(self.events()[-1][5], "APP_CLOSED")

    def test_account_change_and_revocation_keep_original_audit_rows(self):
        access = self.bind()
        manager = self.second(access)
        ordinary = self.service()
        session = ordinary.login("manager", NEW_PASSWORD)
        access.set_admin_active(manager.admin_id, is_active=False)
        with self.assertRaises(SessionRequired):
            ordinary.require_session()
        end = self.events()[-1]
        self.assertEqual(end[:4], ("SESSION_REVOKED", "SYSTEM", None, manager.admin_id))
        self.assertEqual(end[4]["session_id"], session.audit_session_id)
        access.set_admin_active(manager.admin_id, is_active=True)
        ordinary.login("manager", NEW_PASSWORD)
        access.delete_admin_account(manager.admin_id)
        with self.assertRaises(SessionRequired):
            ordinary.require_session()
        self.assertEqual(self.events()[-1][0], "SESSION_REVOKED")
        account_events = self.query("SELECT action FROM audit_logs WHERE target_table='admin_users' AND target_id=? ORDER BY rowid", (manager.admin_id,))
        self.assertEqual(account_events, [("CREATE",), ("UPDATE",), ("UPDATE",), ("UPDATE",)])
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])
        for sql in ("UPDATE audit_logs SET reason='changed'", "DELETE FROM audit_logs"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.write(sql)

    def test_password_attempts_share_limiter_and_audit_without_secret(self):
        access = self.bind()
        for i in range(4):
            with self.assertRaises(InvalidPassword):
                access.change_password(WRONG, NEW_PASSWORD, NEW_PASSWORD)
        with self.assertRaises(LoginLocked):
            access.change_password(WRONG, NEW_PASSWORD, NEW_PASSWORD)
        with patch("app.services.auth_service.verify_password") as verify:
            with self.assertRaises(LoginLocked):
                access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
            verify.assert_not_called()
        with self.assertRaises(LoginLocked):
            self.service().login("owner", PASSWORD)
        self.assertEqual(self.actions().count("PASSWORD_VERIFY_FAILED"), 5)
        self.assertEqual(self.actions().count("LOGIN_LOCKED"), 1)
        self.assertEqual(self.actions().count("PASSWORD_VERIFY_BLOCKED"), 1)
        self.assertEqual(self.actions().count("LOGIN_BLOCKED"), 1)
        self.assertEqual(self.throttle()["failures"], 5)
        self.assertNotIn(WRONG, str(self.events()))

    def test_password_change_records_account_update_and_logout(self):
        access = self.bind()
        access.change_password(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)
        self.expect_no_session()
        self.assertEqual(self.actions(), ["LOGIN_SUCCESS", "LOGOUT"])
        self.assertEqual(self.events()[-1][5], "PASSWORD_CHANGED")
        changes = self.query("SELECT after_json FROM audit_logs WHERE target_table='admin_users' AND action='UPDATE'")
        self.assertEqual(len(changes), 1)
        self.assertIn("password_hash", json.loads(changes[0][0])["_changed_fields"])
        self.assertNotIn(NEW_PASSWORD, changes[0][0])
        self.auth.login("owner", NEW_PASSWORD)

    def test_logout_audit_failure_reports_warning_but_revokes_session(self):
        session = self.auth.login("owner", PASSWORD)
        self.write("""CREATE TRIGGER deny_end BEFORE INSERT ON audit_logs
         WHEN NEW.action='LOGOUT' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertLogs("app.services.auth_audit", level="WARNING") as logs:
            self.assertTrue(self.auth.logout(expected_session=session))
        self.assertTrue(self.auth.last_logout_audit_failed)
        self.assertIn("AUTH_AUDIT_WRITE_FAILED", logs.output[0])
        self.assertEqual(self.actions(), ["LOGIN_SUCCESS"])
        self.expect_no_session()
        self.auth.logout()  # no repeat attempt

    def test_audit_lookup_read_only_and_schema_unchanged(self):
        self.auth.login("owner", PASSWORD)
        from app.services.audit_service import AuditService
        from app.models.audit import AuditActor
        with closing(get_connection(self.db, read_only=True)) as conn:
            rows = AuditService(conn, "b", AuditActor.system()).list_logs(target_table=AUTH_TARGET)
            self.assertEqual([r.action for r in rows], ["LOGIN_SUCCESS"])
        self.assertEqual(self.query("PRAGMA user_version"), [(2,)])


@unittest.skipIf(tk is None, "Tkinter unavailable")
class AuthAuditControllerTests(AuthAuditFixture):
    def setUp(self):
        super().setUp()
        from app.gui.auth_controller import AuthController
        root = Mock()
        root.winfo_children.return_value = []
        root.after.return_value = "timer"
        for name, obj in (("LoginFrame", FrameStub), ("AdminApplication", Mock())):
            mock = patch("app.gui.auth_controller." + name, obj)
            self.addCleanup(mock.stop)
            setattr(self, name, mock.start())
        self.controller = AuthController(root, self.auth)

    def test_controller_manual_logout_and_auto_expiry(self):
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.AdminApplication.call_args.kwargs["on_logout"]()
        self.assertEqual(self.events()[-1][5], "MANUAL")
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.elapsed = 110
        access = self.controller._session_access
        self.controller._check_session(access)
        self.assertIsNone(self.controller.app)
        self.assertEqual(self.events()[-1][0], "SESSION_EXPIRED")
        self.assertIn("자동 로그아웃", self.controller.login_frame.message)

    def test_controller_displays_failure_when_logout_audit_unavailable(self):
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.write("""CREATE TRIGGER deny_end BEFORE INSERT ON audit_logs
         WHEN NEW.action='LOGOUT' BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertLogs("app.services.auth_audit", level="WARNING"):
            self.AdminApplication.call_args.kwargs["on_logout"]()
        self.assertIsNone(self.controller.app)
        self.assertIn("감사 로그 저장에 실패", self.controller.login_frame.message)
        self.expect_no_session()

