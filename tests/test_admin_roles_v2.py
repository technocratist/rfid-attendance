"""STEP 18.8.1: real migration, v2 permissions, retained history, operations."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.database.admin_roles_migration import migrate, check_migration, MigrationError
from app.models.auth import (SUPER_ADMIN, ADMIN, AdminPermissionDenied, SuperAdminProtected,
    AdminAccountNotFound, DuplicateAdminUsername, AuthUnavailable, InvalidPassword,
    SessionRequired, RegistrationClosed)
from app.services.auth_service import AuthService
from app.services.attendance_service import AttendanceService
from app.infrastructure.system_clock import ClockMonitor
from app.models.rfid_input import RFIDInput
from app.services.admin_session_access import AdminSessionAccess
from app.services.backup_service import create_snapshot, restore_snapshot, verify_snapshot
from app.services.system_status_service import SystemStatusService
from scripts.windows_autostart import instance_lock, AlreadyRunning, check_config

from test_admin_login import PASSWORD, NEW_PASSWORD, FrameStub, tk

ROOT = Path(__file__).resolve().parents[1]


def create_db(path, version):
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((ROOT / "app/database" / f"schema_v{version}.sql").read_text(encoding="utf-8"))
        conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
        conn.execute("INSERT INTO devices(device_id,branch_id,device_code,name) VALUES('d','b','DEV','Device')")
        conn.commit()


class Base(unittest.TestCase):
    VERSION = 2

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rfid-role-tests-")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db = self.folder / "fixture.db"
        create_db(self.db, self.VERSION)
        self.elapsed = 100
        self.auth = self.service()

    def service(self):
        return AuthService(self.db, "BR", monotonic=lambda:self.elapsed,
                           idle_timeout_seconds=10, require_role_schema=self.VERSION == 2)

    def query(self, sql, args=(), *, db=None):
        with closing(get_connection(db or self.db, read_only=True)) as conn:
            return [tuple(row) for row in conn.execute(sql, args)]

    def write(self, sql, args=()):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql, args)

    def first(self):
        return self.auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)

    def bind(self, auth=None, username="owner", password=PASSWORD):
        service = auth or self.auth
        return AdminSessionAccess(service, service.login(username,password))

    def second(self, access, username="manager"):
        return access.register_additional_admin(username, "Manager", NEW_PASSWORD, NEW_PASSWORD)


class MigrationTests(Base):
    VERSION = 1

    def test_existing_accounts_migration_preserves_history_and_hashes(self):
        owner = self.first()
        access = self.bind()
        manager = self.second(access)
        before = self.query("SELECT admin_id,username,password_hash,is_active,created_at FROM admin_users ORDER BY admin_id")
        logs = self.query("SELECT * FROM audit_logs ORDER BY rowid")
        with self.assertRaises(MigrationError):
            migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])
        self.assertEqual(check_migration(self.db,super_admin="OWNER",branch_code="BR"),(1,2))
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])
        self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid"),logs)
        result = migrate(self.db, super_admin="OWNER", branch_code="BR")
        self.assertTrue(result.migrated)
        self.assertTrue(result.backup.is_file())
        self.assertEqual(self.query("PRAGMA user_version", db=result.backup), [(1,)])
        self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid", db=result.backup), logs)
        self.assertEqual(self.query("SELECT admin_id,username,password_hash,is_active,created_at FROM admin_users ORDER BY admin_id"), before)
        self.assertEqual(self.query("SELECT username,role FROM admin_users ORDER BY username"),
                         [("manager",ADMIN),("owner",SUPER_ADMIN)])
        self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid")[:-1], logs)
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])
        with self.assertRaises(SessionRequired):
            access.require_session()
        self.assertEqual(AuthService(self.db,"BR",require_role_schema=True).login("owner",PASSWORD).role,SUPER_ADMIN)
        self.assertEqual(AuthService(self.db,"BR",require_role_schema=True).login("manager",NEW_PASSWORD).role,ADMIN)
        self.assertFalse(migrate(self.db, super_admin="owner").migrated)
        with self.assertRaises(MigrationError):
            migrate(self.db, super_admin="manager")

    def test_migration_keeps_inactive_accounts_and_super_can_reactivate(self):
        # Reproduce the three-account migration from the Windows test.
        self.auth.register_first_admin("admin", "Owner", PASSWORD, PASSWORD)
        access = self.bind(username="admin")
        admin2 = self.second(access, "admin2")
        admin3 = self.second(access, "admin3")
        for account in (admin2, admin3):
            self.assertTrue(access.set_admin_active(account.admin_id, is_active=False))
        before = self.query("SELECT username,password_hash,is_active FROM admin_users ORDER BY username")
        migrate(self.db, super_admin="admin", branch_code="BR")
        self.assertEqual(self.query("SELECT username,password_hash,is_active FROM admin_users ORDER BY username"), before)
        self.assertEqual(self.query("SELECT username,role,is_active,deleted_at FROM admin_users ORDER BY username"),
                         [("admin", SUPER_ADMIN, 1, None),
                          ("admin2", ADMIN, 0, None), ("admin3", ADMIN, 0, None)])
        auth = AuthService(self.db, "BR", require_role_schema=True)
        for account in (admin2, admin3):
            with self.subTest(username=account.username), self.assertRaises(InvalidPassword):
                auth.login(account.username, NEW_PASSWORD)
        super_access = AdminSessionAccess(auth, auth.login("admin", PASSWORD))
        self.assertEqual(super_access.session.role, SUPER_ADMIN)
        for account in (admin2, admin3):
            self.assertTrue(super_access.set_admin_active(account.admin_id, is_active=True))
        for account in (admin2, admin3):
            ordinary = AdminSessionAccess(auth, auth.login(account.username, NEW_PASSWORD))
            self.assertEqual(ordinary.require_session().role, ADMIN)
            self.assertEqual(ordinary.session.admin_id, account.admin_id)
            with self.assertRaises(AdminPermissionDenied):
                ordinary.require_manager()
        self.assertEqual(self.query("SELECT username,password_hash FROM admin_users ORDER BY username"),
                         [row[:2] for row in before])

    def test_empty_migration_first_account_becomes_super(self):
        result = migrate(self.db)
        self.assertTrue(result.migrated)
        self.assertEqual(result.account_count, 0)
        auth = AuthService(self.db, "BR", require_role_schema=True)
        self.assertEqual(auth.register_first_admin("owner","Owner",PASSWORD,PASSWORD).role,SUPER_ADMIN)
        self.assertEqual(self.query("PRAGMA integrity_check"), [("ok",)])

    def test_reject_inactive_and_nonexistent_or_no_backup(self):
        self.first()
        manager = self.second(self.bind())
        self.auth.set_admin_active(manager.admin_id,is_active=False)
        for username in ("missing","manager"):
            with self.assertRaises(MigrationError):
                migrate(self.db, super_admin=username)
        with self.assertRaises(MigrationError):
            migrate(self.db, super_admin="owner", backup=self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])

    def test_existing_backup_not_overwritten(self):
        self.first()
        existing=self.folder/"existing.db"
        existing.write_bytes(b"do not overwrite")
        with self.assertRaises(MigrationError):
            migrate(self.db,super_admin="owner",backup=existing)
        self.assertEqual(existing.read_bytes(),b"do not overwrite")
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])

    def test_ddl_failure_rolls_back_and_retains_backup(self):
        self.first()
        target=self.folder/"safe.db"
        with patch("app.database.admin_roles_migration.ROLE_GUARDS_SQL", ("NOT SQL",)):
            with self.assertRaises(sqlite3.Error):
                migrate(self.db,super_admin="owner",backup=target)
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])
        self.assertNotIn("role",[r[1] for r in self.query("PRAGMA table_info(admin_users)")])
        self.assertEqual(self.query("PRAGMA user_version",db=target),[(1,)])

    def test_active_employee_launcher_blocks_migration(self):
        with instance_lock(self.db.with_name(self.db.name+".rfid-launcher.lock")):
            with self.assertRaises(AlreadyRunning):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(1,)])

    def test_v1_live_gui_gate_and_v2_backup_after_v1(self):
        with self.assertRaises(AuthUnavailable):
            AuthService(self.db,"BR",require_role_schema=True)
        with self.assertRaises(AuthUnavailable):
            self.auth.enforce_role_schema()
        v1 = create_snapshot(self.db, self.folder/"backups")
        self.assertEqual(v1.snapshot.schema_version,1)
        migrate(self.db)
        v2 = create_snapshot(self.db, self.folder/"backups", min_age_seconds=3600)
        self.assertTrue(v2.created)
        self.assertEqual(v2.snapshot.schema_version,2)
        for result in (v1,v2):
            self.assertEqual(verify_snapshot(result.snapshot.folder).schema_version,result.snapshot.schema_version)


class RolesTests(Base):
    def setUp(self):
        super().setUp()
        self.owner=self.first()
        self.access=self.bind()

    def test_v2_roles_and_one_super(self):
        self.assertEqual(self.owner.role,SUPER_ADMIN)
        manager=self.second(self.access)
        self.assertEqual(manager.role,ADMIN)
        self.assertEqual(self.access.session.role,SUPER_ADMIN)
        self.assertEqual(self.query("SELECT count(*) FROM admin_users WHERE role='SUPER_ADMIN'"),[(1,)])
        with self.assertRaises(RegistrationClosed):
            self.auth.register_first_admin("new","New",PASSWORD,PASSWORD)

    def test_general_role_denies_all_account_management_but_can_change_password(self):
        manager=self.second(self.access)
        ordinary=self.bind(self.service(),"manager",NEW_PASSWORD)
        self.assertEqual(ordinary.session.role,ADMIN)
        with patch("app.services.auth_service.hash_password") as derive:
            for action in (ordinary.require_manager, ordinary.list_admin_accounts,
                           lambda: ordinary.register_additional_admin("extra","Extra",PASSWORD,PASSWORD),
                           lambda: ordinary.set_admin_active(self.owner.admin_id,is_active=False),
                           lambda: ordinary.delete_admin_account(manager.admin_id)):
                with self.assertRaises(AdminPermissionDenied):
                    action()
            derive.assert_not_called()
        ordinary.change_password(NEW_PASSWORD,PASSWORD,PASSWORD)
        self.assertEqual(self.bind(self.service(),"manager",PASSWORD).session.role,ADMIN)

    def test_super_protected_at_service_and_database(self):
        for action in (lambda:self.access.set_admin_active(self.owner.admin_id,is_active=False),
                       lambda:self.access.delete_admin_account(self.owner.admin_id)):
            with self.assertRaises(SuperAdminProtected):
                action()
        for sql in ("UPDATE admin_users SET is_active=0 WHERE role='SUPER_ADMIN'",
                    "UPDATE admin_users SET role='ADMIN' WHERE role='SUPER_ADMIN'",
                    "DELETE FROM admin_users WHERE role='SUPER_ADMIN'",
                    "INSERT INTO admin_users(admin_id,username,password_hash,display_name,role) VALUES('x','x','x','X','SUPER_ADMIN')"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                self.write(sql)
        self.assertIs(self.access.require_session(),self.access.session)

    def test_soft_delete_preserves_fk_and_audit_revokes_session(self):
        manager=self.second(self.access)
        ordinary=self.bind(self.service(),"manager",NEW_PASSWORD)
        # Add genuine audit history with the manager as actor.
        ordinary.change_password(NEW_PASSWORD,PASSWORD,PASSWORD)
        ordinary=self.bind(self.service(),"manager",PASSWORD)
        old_logs=self.query("SELECT * FROM audit_logs ORDER BY rowid")
        self.assertTrue(self.access.delete_admin_account(manager.admin_id))
        self.assertEqual([a.username for a in self.access.list_admin_accounts()],["owner"])
        state=self.query("SELECT is_active,deleted_at,deleted_by FROM admin_users WHERE admin_id=?",(manager.admin_id,))[0]
        self.assertEqual((state[0],state[2]),(0,self.owner.admin_id))
        self.assertIsInstance(state[1],int)
        self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid")[:-1],old_logs)
        audit=self.query("SELECT admin_id,after_json FROM audit_logs ORDER BY rowid DESC LIMIT 1")[0]
        self.assertEqual(audit[0],self.owner.admin_id)
        self.assertEqual(json.loads(audit[1])["deleted_by"],self.owner.admin_id)
        self.assertNotIn("scrypt",audit[1])
        self.assertEqual(self.query("PRAGMA foreign_key_check"),[])
        with self.assertRaises(SessionRequired):
            ordinary.require_session()
        with self.assertRaises(InvalidPassword):
            self.service().login("manager",PASSWORD)
        with self.assertRaises(DuplicateAdminUsername):
            self.second(self.access,"MANAGER")
        for fn in (lambda:self.access.set_admin_active(manager.admin_id,is_active=True),
                   lambda:self.access.delete_admin_account(manager.admin_id)):
            with self.assertRaises(AdminAccountNotFound):
                fn()
        for sql in ("UPDATE admin_users SET is_active=1 WHERE username='manager'",
                    "UPDATE admin_users SET deleted_at=NULL,deleted_by=NULL WHERE username='manager'",
                    "DELETE FROM admin_users WHERE username='manager'",
                    "INSERT OR REPLACE INTO admin_users(admin_id,username,password_hash,display_name) VALUES('replacement','manager','x','X')"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.write(sql)

    def test_disable_enable_and_delete_inactive(self):
        manager=self.second(self.access)
        self.assertTrue(self.access.set_admin_active(manager.admin_id,is_active=False))
        with self.assertRaises(InvalidPassword):
            self.service().login("manager",NEW_PASSWORD)
        self.assertTrue(self.access.set_admin_active(manager.admin_id,is_active=True))
        self.bind(self.service(),"manager",NEW_PASSWORD)
        self.assertTrue(self.access.set_admin_active(manager.admin_id,is_active=False))
        self.assertTrue(self.access.delete_admin_account(manager.admin_id))
        self.assertEqual(len(self.access.list_admin_accounts()),1)

    def test_audit_error_rolls_back_deletion(self):
        manager=self.second(self.access)
        original=self.query("SELECT * FROM admin_users")
        with patch("app.repositories.audit_repository.AuditRepository.append",side_effect=sqlite3.OperationalError("fixture")):
            with self.assertRaises(AuthUnavailable):
                self.access.delete_admin_account(manager.admin_id)
        self.assertEqual(self.query("SELECT * FROM admin_users"),original)
        with self.assertRaises(SessionRequired):
            self.access.require_session()

    def test_idle_expiry_does_not_authorize_manager_changes(self):
        manager=self.second(self.access)
        self.elapsed=110
        with self.assertRaises(SessionRequired):
            self.access.delete_admin_account(manager.admin_id)
        self.assertEqual(self.query("SELECT deleted_at FROM admin_users WHERE admin_id=?",(manager.admin_id,)),[(None,)])

    def test_employee_preflight_status_and_backup_restore(self):
        self.assertEqual(check_config(self.db,"BR","DEV"),self.db)
        self.assertEqual(SystemStatusService(self.db,self.folder/"backups").load().db_state,"CONNECTED")
        manager=self.second(self.access)
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','E001','Test','2020-01-01')")
        self.write("INSERT INTO rfid_cards(card_id,branch_id,uid,card_number,status) VALUES('c','b','0001234567','001','ENABLED')")
        self.write("INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES('as','b','c','e',100,?)",(manager.admin_id,))
        self.access.delete_admin_account(manager.admin_id)
        # Actual attendance service uses the v2 database; historical card
        # assignment remains valid even though its creator is soft-deleted.
        t = 1797680000
        with closing(get_connection(self.db)) as conn:
            service = AttendanceService(conn,"b","d",clock_monitor=ClockMonitor(t,100.0))
            first=service.process(RFIDInput("0001234567","0001234567",t,100.0,"HID"),action="CHECK_IN")
            second=service.process(RFIDInput("0001234567","0001234567",t+600,700.0,"HID"),action="CHECK_OUT")
            self.assertEqual((first.outcome,second.outcome),("CHECK_IN","CHECK_OUT"))
        self.assertEqual(self.query("PRAGMA foreign_key_check"),[])
        snap=create_snapshot(self.db,self.folder/"backups").snapshot
        dest=self.folder/"restored.db"
        restore_snapshot(snap.folder,dest)
        self.assertEqual(self.query("PRAGMA user_version",db=dest),[(2,)])
        self.assertEqual(self.query("SELECT count(*) FROM attendance_records",db=dest),[(1,)])
        self.assertEqual(AuthService(dest,"BR",require_role_schema=True).login("owner",PASSWORD).role,SUPER_ADMIN)


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RoleControllerTests(Base):
    def test_general_manager_cannot_open_account_modal_even_if_called_directly(self):
        from app.gui.auth_controller import AuthController
        self.first()
        self.second(self.bind())
        self.auth.logout()
        root=Mock()
        root.winfo_children.return_value=[]
        root.after.return_value="timer"
        with patch("app.gui.auth_controller.LoginFrame",FrameStub), \
                patch("app.gui.auth_controller.AdminApplication") as app, \
                patch("app.gui.auth_controller.AdminAccountsDialog") as dialog:
            controller=AuthController(root,self.auth)
            self.assertIsNone(controller.submit_login("manager",NEW_PASSWORD))
            self.assertIsNone(app.call_args.kwargs["on_manage_accounts"])
            controller.open_accounts()
            dialog.assert_not_called()
            self.assertEqual(self.auth.require_session().role,ADMIN)

    def test_super_manager_delete_callback_is_bound_to_current_session(self):
        from app.gui.auth_controller import AuthController
        self.first()
        target=self.second(self.bind())
        self.auth.logout()
        root=Mock();root.winfo_children.return_value=[];root.after.return_value="timer"
        with patch("app.gui.auth_controller.LoginFrame",FrameStub), \
                patch("app.gui.auth_controller.AdminApplication"), \
                patch("app.gui.auth_controller.AdminAccountsDialog") as dialog:
            controller=AuthController(root,self.auth)
            self.assertIsNone(controller.submit_login("owner",PASSWORD))
            controller.open_accounts()
            delete=dialog.call_args.kwargs["on_delete"]
            controller.show_login()
            self.assertIsNone(controller.submit_login("owner",PASSWORD))
            with patch.object(self.auth,"delete_admin_account") as mutate:
                self.assertIsInstance(delete(target.admin_id),SessionRequired)
                mutate.assert_not_called()
            controller.open_accounts()
            self.assertIs(dialog.call_args.kwargs["on_delete"](target.admin_id),True)

    def test_gui_policy_protects_super(self):
        from app.gui.admin_accounts_view import state_actions
        owner=self.first()
        self.assertEqual(state_actions(owner,2),(False,False))

    def test_real_gui_super_delete_and_general_header(self):
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("GUI display unavailable")
        self.addCleanup(root.destroy)
        owner=self.first()
        access=self.bind()
        target=self.second(access)
        ordinary=self.second(access,"manager2")
        access.set_admin_active(ordinary.admin_id, is_active=False)
        self.auth.logout()
        controller=AuthController(root,self.auth,
            context=AdminContext(AdminSettings(self.db,branch_code="BR"),self.auth))
        self.assertIsNone(controller.submit_login("owner",PASSWORD))
        root.update()
        controller.app.accounts_button.invoke()
        root.update()
        modal=controller.dialog
        self.assertIsNotNone(modal, "Admin accounts dialog did not open")
        self.assertEqual(self.auth.require_session().role, SUPER_ADMIN)
        modal.table.tree.selection_set(owner.admin_id)
        modal._update_controls()
        self.assertTrue(modal.disable_button.instate(["disabled"]))
        self.assertTrue(modal.delete_button.instate(["disabled"]))
        modal.table.tree.selection_set(ordinary.admin_id)
        modal._update_controls()
        with patch("app.gui.admin_accounts_view.confirm_save",return_value=True):
            modal.enable_button.invoke()
        root.update()
        self.assertTrue(modal._accounts[ordinary.admin_id].is_active)
        # Verify registering from the actual Tk button remains wired too.
        for key,value in zip(("username","name","password","confirmation"),
                             ("manager3","Third",NEW_PASSWORD,NEW_PASSWORD)):
            modal.fields[key].insert(0,value)
        modal.register_button.invoke()
        root.update()
        self.assertIn("manager3",[a.username for a in modal._accounts.values()])
        modal.table.tree.selection_set(target.admin_id)
        modal._update_controls()
        root.update()
        with patch("app.gui.admin_accounts_view.confirm_delete",return_value=True):
            modal.delete_button.invoke()
        root.update()
        self.assertNotIn(target.admin_id,modal._accounts)
        controller.show_login()
        for username in ("manager2", "manager3"):
            self.assertIsNone(controller.submit_login(username,NEW_PASSWORD))
            root.update()
            self.assertEqual(self.auth.require_session().role, ADMIN)
            self.assertIsNone(controller.app.accounts_button)
            controller.open_accounts()
            self.assertIsNone(controller.dialog)
            controller.show_login()


if __name__=="__main__":
    unittest.main()
