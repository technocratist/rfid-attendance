"""STEP 19.7.1 v4 profile migration, validation, soft deletion and GUI logic."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.database.employee_profile_migration import migrate, check_migration
from app.database.admin_roles_migration import MigrationError
from app.database.schema_versions import supports_attendance_schema
from app.models.employee import (EmployeeValidationError, EmployeeNotFound, EmployeeConflict,
    DuplicateEmployeeCode, EmployeeStateError, EmployeeUnavailable, WORKPLACES, EMPLOYEE_POSITIONS)
from app.services.employee_policy import normalize_phone, normalize_employee
from app.services.employee_service import EmployeeService
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.repositories.dashboard_repository import DashboardRepository
from app.services.backup_service import create_snapshot, verify_snapshot
from test_admin_employee_management import Fixture, DATA, NOW
from test_admin_login import tk

PROFILE = replace(DATA, workplace_code="SS_GN1", position="아르바이트")


class ProfileMigrationTests(Fixture):
    VERSION = 3

    def test_migrate_backup_preserves_legacy_employee_and_branch(self):
        _, access = self.setup_admin()
        self.write("""INSERT INTO employees(employee_id,branch_id,employee_code,name,phone,position,hired_on)
            VALUES('legacy','b','E001','Legacy','01000000000000','직원','2026-01-01')""")
        before = self.query("SELECT employee_id,branch_id,employee_code,name,phone,position,revision FROM employees")
        branches = self.query("SELECT * FROM branches")
        self.assertEqual(check_migration(self.db), (3, 1))
        self.assertEqual(self.query("PRAGMA user_version"), [(3,)])
        result = migrate(self.db)
        self.assertTrue(result.migrated)
        self.assertEqual(self.query("PRAGMA user_version"), [(4,)])
        self.assertEqual(self.query("SELECT employee_id,branch_id,employee_code,name,phone,position,revision FROM employees"),before)
        self.assertEqual(self.query("SELECT * FROM branches"), branches)
        self.assertEqual(self.query("SELECT workplace_code,deleted_at,deleted_by FROM employees"),[(None,None,None)])
        with closing(sqlite3.connect(result.backup)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],3)
        self.assertFalse(migrate(self.db).migrated)
        self.integrity()
        self.assertIsNotNone(EmployeeService(access, require_profile=True).get("legacy"))

    def test_v3_gui_gate(self):
        _, access = self.setup_admin()
        with self.assertRaises(EmployeeUnavailable):
            EmployeeService(access, require_profile=True).branch_info()

    def test_partial_and_rollback(self):
        with patch("app.database.employee_profile_migration.PROFILE_GUARDS_SQL", ("INVALID SQL",)):
            with self.assertRaises(sqlite3.Error):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(3,)])
        self.assertNotIn("workplace_code",[r[1] for r in self.query("PRAGMA table_info(employees)")])
        self.write("ALTER TABLE employees ADD COLUMN workplace_code TEXT")
        with self.assertRaises(MigrationError):
            check_migration(self.db)


class ProfileValidationTests(unittest.TestCase):
    def test_phone_policy(self):
        for prefix in ("010","070","080","090"):
            with self.subTest(prefix=prefix):
                self.assertEqual(normalize_phone(prefix+"12345678"),prefix+"-1234-5678")
                self.assertEqual(normalize_phone(prefix+"-0000-0000"),prefix+"-0000-0000")
        self.assertIsNone(normalize_phone(""))
        for wrong in ("01000000000000","0101234567","010-000-0000","010-1234-56789",
                      "02012345678","05012345678","+819012345678","010 1234 5678",
                      "010-12345678","010１２３４５６７８","010--1234-5678"):
            with self.subTest(wrong=wrong), self.assertRaises(EmployeeValidationError):
                normalize_phone(wrong)

    def test_enumerated_position_and_workplace(self):
        for code in WORKPLACES:
            for position in EMPLOYEE_POSITIONS:
                self.assertEqual(normalize_employee(replace(PROFILE,position=position,workplace_code=code)).workplace_code,code)
        for field,value in (("workplace_code","OTHER"),("position","任意")):
            with self.assertRaises(EmployeeValidationError):
                normalize_employee(replace(PROFILE,**{field:value}))


class ProfileServiceTests(Fixture):
    VERSION = 4

    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.service=EmployeeService(self.access,require_profile=True)

    def test_register_edit_workplace_keeps_rfid_branch_and_audit(self):
        e=self.service.register(replace(PROFILE,phone="09012345678"))
        self.assertEqual((e.phone,e.branch_id,e.workplace_code),("090-1234-5678","b","SS_GN1"))
        e=self.service.update(e.employee_id,replace(e.as_input(),workplace_code="BT_GN2",position="계약직"),expected_revision=e.revision)
        self.assertEqual((e.branch_id,e.workplace_code),("b","BT_GN2"))
        self.assertEqual(self.service.get_by_code(DATA.employee_code),e)
        self.assertEqual(self.service.search(keyword="0901234").items,(e,))
        logs=AdminAuditQueryService(self.access).load(AuditQuery(category="employees")).rows
        self.assertTrue(any("벌툰 강남 2호점" in row.detail for row in logs))
        self.assertNotIn("090-1234-5678",repr(logs))
        with self.assertRaises(EmployeeValidationError):
            self.service.register(replace(PROFILE,employee_code="E002",workplace_code=None))
        self.integrity()

    def test_soft_delete_hides_protects_and_reserves_code(self):
        e=self.service.register(PROFILE)
        with self.assertRaises(EmployeeConflict):
            self.service.delete(e.employee_id,expected_revision=2)
        self.service.delete(e.employee_id,expected_revision=e.revision)
        self.assertEqual(self.service.search().total,0)
        with self.assertRaises(EmployeeNotFound):
            self.service.get(e.employee_id)
        with self.assertRaises(EmployeeNotFound):
            self.service.get_by_code(e.employee_code)
        with self.assertRaises(DuplicateEmployeeCode):
            self.service.register(PROFILE)
        row=self.query("SELECT status,deleted_at,deleted_by,revision FROM employees")[0]
        self.assertEqual((row[0],row[2],row[3]),("INACTIVE",self.owner.admin_id,2))
        self.assertGreater(row[1],0)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("DELETE FROM employees")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE employees SET deleted_at=NULL,deleted_by=NULL,revision=revision+1")
        logs=AdminAuditQueryService(self.access).load(AuditQuery(category="employees")).rows
        self.assertTrue(any(row.event=="직원 삭제" and "삭제 여부: 예" in row.detail for row in logs))
        with closing(get_connection(self.db,read_only=True)) as conn:
            self.assertEqual(DashboardRepository(conn).summary("b",NOW,86399).total_employees,0)
            self.assertTrue(supports_attendance_schema(conn))
        self.integrity()

    def test_delete_guard_and_preserve_attendance(self):
        e=self.service.register(PROFILE)
        self.assign(e.employee_id,self.owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        with self.assertRaises(EmployeeStateError):
            self.service.delete(e.employee_id,expected_revision=1)
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        with self.assertRaises(EmployeeStateError):
            self.service.delete(e.employee_id,expected_revision=1)
        before=self.query("SELECT * FROM attendance_records")
        self.write("UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason='fixture' WHERE assignment_id='as'",(NOW+1000,self.owner.admin_id))
        self.service.delete(e.employee_id,expected_revision=1)
        self.assertEqual(self.query("SELECT * FROM attendance_records"),before)
        self.assertEqual(self.tag(NOW+1100,1200,"CHECK_IN").outcome,"INACTIVE")
        self.integrity()

    def test_delete_audit_failure_rolls_back(self):
        e=self.service.register(PROFILE)
        self.write("""CREATE TRIGGER reject_delete BEFORE INSERT ON audit_logs
                   WHEN NEW.reason='직원 논리적 삭제' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(EmployeeUnavailable):
            self.service.delete(e.employee_id,expected_revision=1)
        self.assertEqual(self.service.get(e.employee_id),e)

    def test_v4_backup(self):
        self.service.register(PROFILE)
        result=create_snapshot(self.db,self.folder/"backups")
        self.assertEqual(verify_snapshot(result.snapshot.folder).schema_version,4)


class DeleteCallbackTests(unittest.TestCase):
    def test_confirm_and_cancel(self):
        if tk is None:
            self.skipTest("Tkinter unavailable")
        from app.gui.pages.employees import EmployeesPage
        page=object.__new__(EmployeesPage)
        page._visible=True; page.form=None; page._delete_pending=None
        page._branch=("BR","Test"); page.theme=Mock()
        page.operation=Mock(); page.authorize=Mock(); page._buttons=Mock()
        page.refresh=Mock(return_value=True); page._message=Mock()
        page.table=Mock(); page.table.selected_ids.return_value=("e",)
        page._rows={"e":Mock(employee_id="e",revision=7)}
        with patch("app.gui.pages.employees.confirm_delete",return_value=False):
            self.assertFalse(page.delete_selected())
        page.operation.assert_not_called()
        with patch("app.gui.pages.employees.confirm_delete",return_value=True):
            self.assertTrue(page.delete_selected())
        page.operation.assert_called_once_with("delete","e",expected_revision=7)

    def test_confirm_timeout_no_write(self):
        if tk is None:
            self.skipTest("Tkinter unavailable")
        from app.gui.pages.employees import EmployeesPage
        page=object.__new__(EmployeesPage)
        page._visible=True; page.form=None; page._delete_pending=None
        page.theme=Mock(); page.operation=Mock(); page.authorize=Mock(); page._buttons=Mock()
        page.table=Mock(); page.table.selected_ids.return_value=("e",)
        page._rows={"e":Mock(employee_id="e",revision=7)}
        def timeout(*args):
            page._visible=False
            page._delete_pending=None
            return True
        with patch("app.gui.pages.employees.confirm_delete",side_effect=timeout):
            self.assertFalse(page.delete_selected())
        page.operation.assert_not_called()


if __name__=="__main__":
    unittest.main()
