"""STEP 18.11: end-to-end administrator authentication release scenarios.

Uses only temporary SQLite databases, real KDFs, real session/authorization and
audit Services. Wall/monotonic clocks are controllable to avoid waiting for
lockout/idle expiry. Desktop tests exercise actual Tk widgets and skip only
when no graphical display is available.
"""
from contextlib import closing
from datetime import date
import json
import sqlite3
import unittest
from unittest.mock import patch

from app.database.connection import get_connection
from app.database.admin_roles_migration import migrate
from app.infrastructure.password_hasher import verify_password
from app.infrastructure.system_clock import ClockMonitor
from app.models.auth import (
    ADMIN, SUPER_ADMIN, AuthSetupRequired, AuthUnavailable, AdminPermissionDenied,
    DuplicateAdminUsername, InvalidPassword, LoginLocked, PasswordConfirmationError,
    RegistrationClosed, RegistrationInputError, SessionExpired, SessionRequired,
    SuperAdminProtected, MAX_FAILURES, LOCK_SECONDS,
)
from app.models.rfid_input import RFIDInput
from app.repositories.admin_repository import THROTTLE_KEY
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.admin_session_access import AdminSessionAccess
from app.services.attendance_service import AttendanceService
from app.services.auth_audit import AUTH_TARGET, UNKNOWN_TARGET
from app.services.auth_service import AuthService
from app.services.dashboard_service import DashboardService
from test_admin_roles_v2 import Base
from test_admin_login import PASSWORD, NEW_PASSWORD, WRONG, tk

CHANGED_PASSWORD = "Integration fixture replacement password 18.11"
UNKNOWN_USERNAME = "nonexistent-fixture-1811"


class IntegrationFixture(Base):
    def setUp(self):
        self.now = 1798500000
        super().setUp()

    def service(self):
        return AuthService(self.db, "BR", now=lambda: self.now,
                           monotonic=lambda: self.elapsed, idle_timeout_seconds=10,
                           require_role_schema=self.VERSION == 2)

    def login_as(self, auth, username="owner", password=PASSWORD):
        return AdminSessionAccess(auth, auth.login(username, password))

    def accounts(self):
        return self.query("SELECT username,role,is_active,deleted_at FROM admin_users ORDER BY username")

    def audit_rows(self):
        return self.query("SELECT * FROM audit_logs ORDER BY rowid")

    def auth_events(self):
        return self.query(
            "SELECT action, actor_type, admin_id, target_id, after_json, reason "
            "FROM audit_logs WHERE target_table=? ORDER BY rowid", (AUTH_TARGET,))

    def related(self, session):
        return [(action, actor, admin_id, target, reason)
                for action, actor, admin_id, target, raw, reason in self.auth_events()
                if raw and json.loads(raw).get("session_id") == session.audit_session_id]

    def assert_session_end(self, session, action, reason):
        rows = self.related(session)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ("LOGIN_SUCCESS", "ADMIN", session.admin_id,
                                   session.admin_id, "LOGIN_SUCCESS"))
        expected_actor = "ADMIN" if reason in ("MANUAL", "APP_CLOSED", "RELOGIN") else "SYSTEM"
        self.assertEqual(rows[1], (action, expected_actor,
                                   session.admin_id if expected_actor == "ADMIN" else None,
                                   session.admin_id, reason))

    def assert_sanitized(self, view=None):
        raw = repr(self.audit_rows()) + repr(view)
        for secret in (PASSWORD, NEW_PASSWORD, WRONG, CHANGED_PASSWORD, UNKNOWN_USERNAME):
            self.assertNotIn(secret, raw)
        for (encoded,) in self.query("SELECT password_hash FROM admin_users"):
            self.assertNotIn(encoded, raw)

    def assert_integrity(self):
        self.assertEqual(self.query("PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])

    def throttle(self):
        rows = self.query("SELECT value_json FROM app_settings WHERE setting_key=?", (THROTTLE_KEY,))
        return json.loads(rows[0][0]) if rows else {"failures":0,"locked_until":0}


class AuthServiceIntegrationTests(IntegrationFixture):
    def test_first_signup_password_hash_duplicate_and_relaunch(self):
        self.assertTrue(self.auth.can_register_first_admin())
        with self.assertRaises(AuthSetupRequired):
            self.auth.check_ready()
        with self.assertRaises(RegistrationInputError):
            self.auth.register_first_admin("x", "Owner", PASSWORD, PASSWORD)
        with self.assertRaises(PasswordConfirmationError):
            self.auth.register_first_admin("owner", "Owner", PASSWORD, WRONG)
        self.assertEqual(self.accounts(), [])
        self.assertEqual(self.audit_rows(), [])
        owner = self.first()
        self.assertEqual(owner.role, SUPER_ADMIN)
        self.assertFalse(self.auth.can_register_first_admin())
        with self.assertRaises(SessionRequired):
            self.auth.require_session()  # signup is not automatic login
        restarted = self.service()
        restarted.check_ready()
        with self.assertRaises(RegistrationClosed):
            restarted.register_first_admin("other", "Other", NEW_PASSWORD, NEW_PASSWORD)
        super_access = self.login_as(restarted, "OWNER")
        manager = self.second(super_access)
        before = self.audit_rows()
        with self.assertRaises(DuplicateAdminUsername):
            self.second(super_access, "MANAGER")
        self.assertEqual(self.audit_rows(), before)
        self.assertEqual([r[:3] for r in self.accounts()],
                         [("manager",ADMIN,1),("owner",SUPER_ADMIN,1)])
        hashes = dict(self.query("SELECT username,password_hash FROM admin_users"))
        self.assertTrue(verify_password(PASSWORD, hashes["owner"]))
        self.assertTrue(verify_password(NEW_PASSWORD, hashes["manager"]))
        self.assertNotEqual(hashes["owner"], hashes["manager"])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE target_table='admin_users' AND action='CREATE'"), [(2,)])
        self.assertEqual(self.query("SELECT actor_type,admin_id,target_id FROM audit_logs WHERE target_table='admin_users' ORDER BY rowid"),
                         [("SYSTEM",None,owner.admin_id),("ADMIN",owner.admin_id,manager.admin_id)])
        restarted.logout(expected_session=super_access.session)
        self.assert_session_end(super_access.session, "LOGOUT", "MANUAL")
        self.assert_sanitized()
        self.assert_integrity()

    def test_lockout_cross_instance_recovery_and_audit_projection(self):
        owner = self.first()
        for i in range(MAX_FAILURES):
            username = UNKNOWN_USERNAME if i == 1 else "owner"
            error = LoginLocked if i == MAX_FAILURES-1 else InvalidPassword
            with self.assertRaises(error):
                self.service().login(username, WRONG)
        until = self.now + LOCK_SECONDS
        self.assertEqual(self.throttle(), {"failures":MAX_FAILURES,"locked_until":until})
        restarted = self.service()
        self.now += 1
        with self.assertRaises(LoginLocked) as cm:
            restarted.login("OWNER", PASSWORD)
        self.assertEqual(cm.exception.seconds, LOCK_SECONDS-1)
        self.assertEqual(self.throttle()["locked_until"], until)
        with self.assertRaises(SessionRequired):
            restarted.require_session()
        self.now = until
        super_access = self.login_as(restarted)
        self.assertEqual(self.throttle(), {"failures":0,"locked_until":0})
        viewer = AdminAuditQueryService(super_access)
        original = self.audit_rows()
        events = self.auth_events()
        self.assertEqual([r[0] for r in events],
                         ["LOGIN_FAILED"]*MAX_FAILURES + ["LOGIN_LOCKED","LOGIN_BLOCKED","LOGIN_SUCCESS"])
        self.assertEqual(events[1][:4], ("LOGIN_FAILED","SYSTEM",None,UNKNOWN_TARGET))
        self.assertEqual(events[-2][:4], ("LOGIN_BLOCKED","SYSTEM",None,owner.admin_id))
        rows = viewer.load(AuditQuery(category="admin_auth")).rows
        self.assertEqual(len(rows), MAX_FAILURES+3)
        self.assertEqual(len(viewer.load(AuditQuery(action="LOGIN_FAILED",search="owner")).rows), MAX_FAILURES-1)
        self.assertTrue(any(row.actor=="SYSTEM (시스템)" and row.target=="알 수 없는 계정" for row in rows))
        self.assertEqual(self.audit_rows(), original)  # audit viewer is read-only
        self.assert_sanitized(rows)

    def test_roles_password_change_disable_reenable_and_soft_delete(self):
        owner = self.first()
        sup = self.login_as(self.auth)
        manager = self.second(sup)
        ordinary_auth = self.service()
        ordinary = self.login_as(ordinary_auth, "manager", NEW_PASSWORD)
        self.assertEqual(ordinary.session.role, ADMIN)
        self.assertEqual(DashboardService(self.db, ordinary).load().branch_code, "BR")
        before = self.audit_rows()
        for denied in (
            ordinary.list_admin_accounts,
            lambda: ordinary.register_additional_admin("forbidden","X",PASSWORD,PASSWORD),
            lambda: ordinary.set_admin_active(manager.admin_id,is_active=False),
            lambda: ordinary.delete_admin_account(manager.admin_id),
            lambda: AdminAuditQueryService(ordinary).load(AuditQuery()),
        ):
            with self.assertRaises(AdminPermissionDenied):
                denied()
        for protected in (lambda: sup.set_admin_active(owner.admin_id,is_active=False),
                          lambda: sup.delete_admin_account(owner.admin_id)):
            with self.assertRaises(SuperAdminProtected):
                protected()
        self.assertEqual(self.audit_rows(), before)
        with self.assertRaises(InvalidPassword):
            ordinary.change_password(WRONG, CHANGED_PASSWORD, CHANGED_PASSWORD)
        ordinary.change_password(NEW_PASSWORD, CHANGED_PASSWORD, CHANGED_PASSWORD)
        self.assert_session_end(ordinary.session, "LOGOUT", "PASSWORD_CHANGED")
        with self.assertRaises(SessionRequired):
            ordinary.require_session()
        with self.assertRaises(InvalidPassword):
            ordinary_auth.login("manager",NEW_PASSWORD)
        ordinary = self.login_as(ordinary_auth, "manager", CHANGED_PASSWORD)
        self.assertTrue(sup.set_admin_active(manager.admin_id,is_active=False))
        with self.assertRaises(SessionRequired):
            ordinary.require_session()
        self.assert_session_end(ordinary.session, "SESSION_REVOKED", "ACCOUNT_CHANGED")
        with self.assertRaises(InvalidPassword):
            ordinary_auth.login("manager",CHANGED_PASSWORD)
        self.assertTrue(sup.set_admin_active(manager.admin_id,is_active=True))
        ordinary = self.login_as(ordinary_auth, "manager", CHANGED_PASSWORD)
        self.assertTrue(sup.delete_admin_account(manager.admin_id))
        with self.assertRaises(SessionRequired):
            ordinary.require_session()
        self.assert_session_end(ordinary.session, "SESSION_REVOKED","ACCOUNT_CHANGED")
        self.assertEqual([a.username for a in sup.list_admin_accounts()], ["owner"])
        with self.assertRaises(DuplicateAdminUsername):
            self.second(sup, "MANAGER")
        with self.assertRaises(InvalidPassword):
            ordinary_auth.login("manager",CHANGED_PASSWORD)
        deleted, = self.query("SELECT is_active,deleted_at,deleted_by FROM admin_users WHERE admin_id=?", (manager.admin_id,))
        self.assertEqual(deleted[0],0)
        self.assertIsNotNone(deleted[1])
        self.assertEqual(deleted[2],owner.admin_id)
        rows = AdminAuditQueryService(sup).load(AuditQuery(search="manager")).rows
        self.assertTrue(any("[삭제됨]" in r.target for r in rows))
        account_events = self.query("SELECT reason FROM audit_logs WHERE target_table='admin_users' AND target_id=? ORDER BY rowid",(manager.admin_id,))
        self.assertEqual(account_events, [(r,) for r in ("추가 관리자 계정 등록","관리자 비밀번호 변경",
                         "관리자 계정 비활성화","관리자 계정 활성화","관리자 계정 논리적 삭제")])
        self.assert_sanitized(rows)
        self.assert_integrity()

    def test_activity_timeout_old_handle_and_relogin(self):
        self.first()
        access = self.login_as(self.auth)
        view = AdminAuditQueryService(access)
        self.elapsed = 106
        access.record_activity()
        self.elapsed = 115
        view.load(AuditQuery())  # query does not reset idle budget
        self.assertEqual(access.idle_remaining_ms(),1000)
        self.elapsed = 116
        with self.assertRaises(SessionExpired):
            view.load(AuditQuery())
        self.assert_session_end(access.session,"SESSION_EXPIRED","IDLE_TIMEOUT")
        for operation in (access.record_activity, access.list_admin_accounts,
                          lambda: view.load(AuditQuery()),
                          lambda: DashboardService(self.db,access).load()):
            with self.assertRaises(SessionRequired):
                operation()
        new = self.login_as(self.auth)
        self.assertNotEqual(new.session.audit_session_id,access.session.audit_session_id)
        self.assertFalse(self.auth.logout(expected_session=access.session))
        with self.assertRaises(SessionRequired):
            access.record_activity()
        self.assertIs(new.require_session(),new.session)
        self.auth.logout(expected_session=new.session,reason="APP_CLOSED")
        self.assert_session_end(new.session,"LOGOUT","APP_CLOSED")
        self.assert_sanitized()
        self.assert_integrity()

    def test_audit_write_failure_is_fail_closed_but_logout_clears_session(self):
        self.first()
        self.write("""CREATE TRIGGER reject_auth_audit BEFORE INSERT ON audit_logs
            WHEN NEW.target_table='admin_auth' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        before = self.audit_rows()
        for password in (WRONG,PASSWORD):
            with self.assertRaises(AuthUnavailable):
                self.auth.login("owner",password)
            with self.assertRaises(SessionRequired):
                self.auth.require_session()
            self.assertEqual(self.throttle(),{"failures":0,"locked_until":0})
            self.assertEqual(self.audit_rows(),before)
        self.write("DROP TRIGGER reject_auth_audit")
        sess = self.login_as(self.auth)
        self.write("""CREATE TRIGGER reject_terminal BEFORE INSERT ON audit_logs
            WHEN NEW.action='LOGOUT' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertLogs("app.services.auth_audit",level="WARNING"):
            self.assertTrue(self.auth.logout(expected_session=sess.session))
        self.assertTrue(self.auth.last_logout_audit_failed)
        with self.assertRaises(SessionRequired):
            sess.require_session()
        self.write("DROP TRIGGER reject_terminal")
        new = self.login_as(self.auth)
        self.assertIs(new.require_session(),new.session)
        self.assertFalse(self.auth.logout(expected_session=sess.session))
        self.assert_integrity()

    def test_employee_attendance_independent_of_admin_login_and_lock(self):
        owner = self.first()
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E001','Fixture','2020-01-01')")
        self.write("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number,status) VALUES('c','b','0001234567','001','ENABLED')")
        self.write("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,?)",(owner.admin_id,))
        for i in range(MAX_FAILURES):
            with self.assertRaises(LoginLocked if i==MAX_FAILURES-1 else InvalidPassword):
                self.auth.login("owner", WRONG)
        self.assertEqual(self.throttle()["failures"],MAX_FAILURES)
        before = self.audit_rows()
        with closing(get_connection(self.db)) as conn:
            service = AttendanceService(conn,"b","d",clock_monitor=ClockMonitor(self.now,100.0))
            first=service.process(RFIDInput("0001234567","0001234567",self.now,100.0,"HID"), action="CHECK_IN")
            last=service.process(RFIDInput("0001234567","0001234567",self.now+600,700.0,"HID"), action="CHECK_OUT")
        self.assertEqual((first.outcome,last.outcome),("CHECK_IN","CHECK_OUT"))
        self.assertEqual(self.query("SELECT status FROM attendance_records"),[("COMPLETED",)])
        self.assertEqual(self.audit_rows(),before)  # unchanged authentication audit
        self.assertEqual(self.throttle()["failures"],MAX_FAILURES)
        self.assert_integrity()


class AuthMigrationIntegrationTests(IntegrationFixture):
    VERSION = 1

    def test_migrated_accounts_login_and_view_old_history(self):
        owner = self.first()
        legacy = self.login_as(self.auth)
        manager = self.second(legacy)
        legacy.set_admin_active(manager.admin_id,is_active=False)
        before = self.audit_rows()
        credentials = self.query("SELECT username,password_hash,is_active FROM admin_users ORDER BY username")
        result = migrate(self.db,super_admin="OWNER",branch_code="BR")
        self.assertTrue(result.migrated)
        self.assertEqual(self.query("PRAGMA user_version",db=result.backup),[(1,)])
        self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid",db=result.backup),before)
        self.assertEqual(self.query("SELECT username,password_hash,is_active FROM admin_users ORDER BY username"),credentials)
        with self.assertRaises(SessionRequired):
            legacy.require_session()
        modern = AuthService(self.db,"BR", require_role_schema=True,now=lambda:self.now,
                             monotonic=lambda:self.elapsed,idle_timeout_seconds=10)
        sup = self.login_as(modern)
        self.assertEqual(sup.session.admin_id,owner.admin_id)
        self.assertEqual(sup.session.role,SUPER_ADMIN)
        self.assertTrue(sup.set_admin_active(manager.admin_id,is_active=True))
        member = self.login_as(AuthService(self.db,"BR",require_role_schema=True),"manager",NEW_PASSWORD)
        self.assertEqual(member.session.role,ADMIN)
        rows = AdminAuditQueryService(sup).load(AuditQuery(category="admin_users")).rows
        self.assertTrue(any(r.reason=="최초 관리자 회원가입" for r in rows))
        self.assertTrue(any("스키마 마이그레이션" in r.reason for r in rows))
        self.assertEqual(self.audit_rows()[:len(before)],before)
        self.assert_sanitized(rows)
        self.assert_integrity()


@unittest.skipIf(tk is None, "Tkinter unavailable")
class AuthDesktopIntegrationTests(IntegrationFixture):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.controller = None
        self.addCleanup(self._close)
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        self.controller = AuthController(self.root,self.auth,
            context=AdminContext(AdminSettings(self.db,"BR",idle_timeout_seconds=10),self.auth))
        self.root.update()

    def _close(self):
        try:
            if self.controller is not None:
                self.controller.close()
            else:
                self.root.destroy()
        except tk.TclError:
            pass

    @staticmethod
    def fill(field, value):
        field.delete(0,"end")
        field.insert(0,value)

    def signup(self, confirmation=PASSWORD):
        form = self.controller.registration_frame
        for key,value in (("username","owner"),("display_name","Owner"),
                          ("password",PASSWORD),("confirmation",confirmation)):
            self.fill(form.entries[key],value)
        form.submit_button.invoke()
        self.root.update()

    def submit_login(self, username, password):
        form = self.controller.login_frame
        self.fill(form.username_entry,username)
        self.fill(form.password_entry,password)
        form.button.invoke()
        self.root.update()
        return self.controller.app

    def open_accounts(self, app):
        app.accounts_button.invoke()
        self.root.update()
        dialog = self.controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.winfo_exists())
        return dialog

    def add_account(self, dialog, username="manager"):
        for key,value in (("username",username),("name","Manager"),
                          ("password",NEW_PASSWORD),("confirmation",NEW_PASSWORD)):
            self.fill(dialog.fields[key],value)
        dialog.register_button.invoke()
        self.root.update()

    def test_signup_invalid_login_duplicate_account_role_and_audit(self):
        signup = self.controller.registration_frame
        self.assertIsNotNone(signup)
        self.assertIsNone(self.controller.app)
        self.signup(WRONG)
        self.assertIs(self.controller.registration_frame,signup)
        self.assertEqual(self.accounts(),[])
        self.assertEqual(signup.entries["password"].get(),"")
        self.signup()
        self.assertFalse(signup.winfo_exists())
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.submit_login("owner",WRONG))
        self.assertEqual(self.controller.login_frame.password_entry.get(),"")
        app = self.submit_login("OWNER",PASSWORD)
        self.assertIsNotNone(app)
        dialog = self.open_accounts(app)
        self.add_account(dialog)
        self.assertEqual(len(dialog.table.tree.get_children()),2)
        self.add_account(dialog,"MANAGER")
        self.assertEqual(len(dialog.table.tree.get_children()),2)
        self.assertTrue(dialog.fields["username"].instate(["invalid"]))
        dialog.close_button.invoke()
        app.nav_buttons["audit"].invoke()
        self.root.update()
        page = app.pages["audit"]
        page.action.set("로그인 실패")
        page.search_button.invoke()
        ids = page.table.tree.get_children()
        self.assertEqual(len(ids),1)
        page.table.tree.selection_set(ids[0])
        self.root.update()
        self.assertIn("SYSTEM",page.detail_text.get("1.0","end"))
        app.logout_button.invoke()
        self.root.update()
        self.assertFalse(app.winfo_exists())
        app = self.submit_login("manager",NEW_PASSWORD)
        self.assertIsNotNone(app)
        self.assertIsNone(app.accounts_button)
        self.assertNotIn("audit",app.nav_buttons)
        self.assertFalse(app.show_page("audit"))
        self.controller.open_accounts()
        self.assertIsNone(self.controller.dialog)
        self.assert_sanitized()

    def test_account_toggle_and_password_change_through_widgets(self):
        self.signup()
        app = self.submit_login("owner",PASSWORD)
        dialog = self.open_accounts(app)
        self.add_account(dialog)
        target = next(a for a in dialog._accounts.values() if a.username=="manager")
        dialog.table.tree.selection_set(target.admin_id)
        self.root.update()
        with patch("app.gui.admin_accounts_view.confirm_save",return_value=True):
            dialog.disable_button.invoke()
        self.root.update()
        self.assertFalse(dialog._accounts[target.admin_id].is_active)
        dialog.close_button.invoke()
        app.logout_button.invoke()
        self.root.update()
        self.assertIsNone(self.submit_login("manager",NEW_PASSWORD))
        app = self.submit_login("owner",PASSWORD)
        dialog = self.open_accounts(app)
        dialog.table.tree.selection_set(target.admin_id)
        self.root.update()
        with patch("app.gui.admin_accounts_view.confirm_save",return_value=True):
            dialog.enable_button.invoke()
        self.root.update()
        self.assertTrue(dialog._accounts[target.admin_id].is_active)
        dialog.close_button.invoke()
        app.logout_button.invoke()
        self.root.update()
        app = self.submit_login("manager",NEW_PASSWORD)
        app.password_button.invoke()
        self.root.update()
        change = self.controller.dialog
        self.assertIsNotNone(change)
        for field,value in zip(change.entries,(NEW_PASSWORD,CHANGED_PASSWORD,CHANGED_PASSWORD)):
            self.fill(field,value)
        change.save_button.invoke()
        self.root.update()
        self.assertFalse(change.winfo_exists())
        self.assertIsNone(self.controller.app)
        self.assertIsNone(self.submit_login("manager",NEW_PASSWORD))
        self.assertIsNotNone(self.submit_login("manager",CHANGED_PASSWORD))
        self.assert_sanitized()
        self.assert_integrity()

    def test_session_timeout_cleans_popup_and_rejects_stale_callbacks(self):
        self.signup()
        app = self.submit_login("owner",PASSWORD)
        app.nav_buttons["audit"].invoke()
        self.root.update()
        page = app.pages["audit"]
        popup = page.start_entry.open()
        self.assertIsNotNone(popup)
        old = self.controller._session_access
        self.elapsed += 10
        self.controller._check_session(old)
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(popup.winfo_exists())
        self.assertFalse(app.winfo_exists())
        self.assertIsNone(self.root.grab_current())
        self.assert_session_end(old.session,"SESSION_EXPIRED","IDLE_TIMEOUT")
        relogged = self.submit_login("owner",PASSWORD)
        self.assertIsNotNone(relogged)
        self.controller._check_session(old)
        self.controller._logout_bound(old,"stale fixture")
        self.assertIs(self.controller.app,relogged)
        self.assertIsNotNone(self.auth.require_session())


if __name__ == "__main__":
    unittest.main()
