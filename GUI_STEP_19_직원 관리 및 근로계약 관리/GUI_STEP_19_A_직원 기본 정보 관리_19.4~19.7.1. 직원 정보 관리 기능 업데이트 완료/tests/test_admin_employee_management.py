"""STEP 19.1-19.3: real v2 -> v3 migration, repository and authenticated service."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from app.database.admin_roles_migration import MigrationError
from app.database.connection import get_connection
from app.database.employee_migration import check_migration, migrate
from app.database.schema_versions import supports_attendance_schema
from app.infrastructure.system_clock import ClockMonitor
from app.models.auth import ADMIN, SUPER_ADMIN, AuthUnavailable, SessionRequired
from app.models.employee import (
    DuplicateEmployeeCode, EmployeeConflict, EmployeeInput, EmployeeNotFound,
    EmployeeStateError, EmployeeUnavailable, EmployeeValidationError,
)
from app.models.rfid_input import RFIDInput
from app.repositories.employee_repository import EmployeeRepository
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.admin_session_access import AdminSessionAccess
from app.services.attendance_service import AttendanceService
from app.services.auth_service import AuthService
from app.services.backup_service import create_snapshot, restore_snapshot, verify_snapshot
from app.services.dashboard_service import DashboardService
from app.services.employee_policy import normalize_employee
from app.services.employee_service import EmployeeService
from app.services.system_status_service import SystemStatusService
from scripts.windows_autostart import instance_lock, AlreadyRunning, check_config
from scripts.migrate_employees import main as migration_cli
from test_admin_roles_v2 import create_db
from test_admin_login import PASSWORD, NEW_PASSWORD

DATA = EmployeeInput("E001", "Fixture 직원", "2026-01-01", "010-1234-0000", "아르바이트")
NOW = 1798500000


class Fixture(unittest.TestCase):
    VERSION = 2

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="rfid-step19-")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db = self.folder / "fixture.db"
        create_db(self.db, self.VERSION)
        self.elapsed = 100

    def query(self, sql, args=(), *, db=None):
        with closing(get_connection(db or self.db, read_only=True)) as conn:
            return [tuple(r) for r in conn.execute(sql, args)]

    def write(self, sql, args=()):
        with closing(get_connection(self.db)) as conn:
            conn.execute(sql, args)

    def auth(self, branch="BR"):
        return AuthService(self.db, branch, now=lambda: NOW,
                           monotonic=lambda: self.elapsed, idle_timeout_seconds=10,
                           require_role_schema=True)

    def setup_admin(self):
        auth = self.auth()
        owner = auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)
        access = AdminSessionAccess(auth, auth.login("owner", PASSWORD))
        return owner, access

    def tag(self, at, mono, action):
        with closing(get_connection(self.db)) as conn:
            service = AttendanceService(conn, "b", "d",
                                       clock_monitor=ClockMonitor(at, mono))
            return service.process(RFIDInput("0001234567", "0001234567", at, mono, "HID"), action=action)

    def assign(self, employee_id, admin_id):
        self.write("""INSERT INTO rfid_cards(card_id,branch_id,uid,card_number,status)
            VALUES('c','b','0001234567','001','ENABLED')""")
        self.write("""INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,
            assigned_at,assigned_by) VALUES('as','b','c',?,100,?)""", (employee_id, admin_id))

    def integrity(self):
        self.assertEqual(self.query("PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])


class MigrationTests(Fixture):
    def test_backup_preserves_all_existing_rows_and_roles_rfid_history(self):
        owner, access = self.setup_admin()
        member = access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        access.delete_admin_account(member.admin_id)
        self.write("""INSERT INTO employees(employee_id,branch_id,employee_code,name,phone,hired_on)
            VALUES('legacy','b','A001','Legacy','010-0000-1111','2020-01-01')""")
        self.assign("legacy", owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        access.auth.logout()
        # Capture every original table (including secrets, only in test memory).
        tables = [r[0] for r in self.query("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")
                  if not r[0].startswith("sqlite_")]
        cols = {t: [r[1] for r in self.query(f"PRAGMA table_info({t})")] for t in tables}
        before = {t: self.query(f"SELECT {','.join(cols[t])} FROM {t} ORDER BY rowid") for t in tables}
        self.assertEqual(check_migration(self.db), (2, 1))
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])
        result = migrate(self.db)
        self.assertTrue(result.migrated)
        self.assertEqual(result.employee_count,1)
        self.assertEqual(self.query("PRAGMA user_version",db=result.backup),[(2,)])
        self.assertEqual(self.query("PRAGMA journal_mode",db=result.backup),[("delete",)])
        self.assertEqual(self.query("PRAGMA user_version"),[(3,)])
        for t in tables:
            sql=f"SELECT {','.join(cols[t])} FROM {t} ORDER BY rowid"
            self.assertEqual(self.query(sql),before[t],t)
            self.assertEqual(self.query(sql,db=result.backup),before[t],t)
        self.assertEqual(self.query("SELECT position,revision FROM employees"),[(None,1)])
        self.assertFalse(migrate(self.db).migrated)
        self.integrity()
        auth=self.auth()
        sup=AdminSessionAccess(auth,auth.login("owner",PASSWORD))
        self.assertEqual(sup.session.role,SUPER_ADMIN)
        self.assertEqual(EmployeeService(sup).get("legacy").phone,"010-0000-1111")
        self.assertEqual([a.username for a in sup.list_admin_accounts()],["owner"])
        self.assertTrue(AdminAuditQueryService(sup).load(AuditQuery()).rows)
        self.assertEqual(DashboardService(self.db,sup).load().branch_code,"BR")
        self.assertEqual(SystemStatusService(self.db,self.folder/"backups").load().schema_version,3)
        self.assertEqual(check_config(self.db,"BR","DEV"),self.db)

    def test_case_duplicate_preflight_refuses_without_touching_rows(self):
        for ident,code in (("e1","Code"),("e2","CODE")):
            self.write("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on)
                VALUES(?,'b',?,'Fixture','2020-01-01')""",(ident,code))
        before=self.query("SELECT * FROM employees ORDER BY employee_id")
        for run in (check_migration,migrate):
            with self.assertRaises(MigrationError):
                run(self.db)
        self.assertEqual(self.query("SELECT * FROM employees ORDER BY employee_id"),before)
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])
        self.assertFalse(list(self.folder.glob("*.pre_v3_*.db")))

    def test_failed_ddl_rolls_back_and_keeps_backup(self):
        backup=self.folder/"safe.db"
        with patch("app.database.employee_migration.EMPLOYEE_GUARDS_SQL",("INVALID SQL",)):
            with self.assertRaises(sqlite3.Error):
                migrate(self.db,backup=backup)
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])
        self.assertNotIn("position",[r[1] for r in self.query("PRAGMA table_info(employees)")])
        self.assertEqual(self.query("PRAGMA user_version",db=backup),[(2,)])
        with self.assertRaises(MigrationError):
            migrate(self.db,backup=backup)
        self.integrity()

    def test_v1_missing_and_locked_sources_rejected(self):
        other=self.folder/"legacy.db"
        create_db(other,1)
        with self.assertRaises(MigrationError):
            migrate(other)
        self.assertEqual(self.query("PRAGMA user_version",db=other),[(1,)])
        with self.assertRaises(MigrationError):
            migrate(self.folder/"absent.db")
        with instance_lock(self.db.with_name(self.db.name+".rfid-launcher.lock")):
            with self.assertRaises(AlreadyRunning):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])

    def test_cli_check_apply_and_repeat(self):
        self.assertEqual(migration_cli(["--db",str(self.db),"--check"]),0)
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])
        self.assertEqual(migration_cli(["--db",str(self.db),"--apply"]),0)
        self.assertEqual(migration_cli(["--db",str(self.db),"--apply"]),0)
        self.assertEqual(len(list(self.folder.glob("*.pre_v3_*.db"))),1)

    def test_fresh_v3_schema_matches_migrated_and_backups(self):
        old=create_snapshot(self.db,self.folder/"snapshots")
        migrate(self.db)
        fresh=self.folder/"fresh.db"
        create_db(fresh,3)
        self.assertEqual(self.query("PRAGMA table_info(employees)"),
                         self.query("PRAGMA table_info(employees)",db=fresh))
        self.assertEqual(self.query("SELECT type,name FROM sqlite_schema ORDER BY type,name"),
                         self.query("SELECT type,name FROM sqlite_schema ORDER BY type,name",db=fresh))
        new=create_snapshot(self.db,self.folder/"snapshots",min_age_seconds=3600)
        self.assertTrue(new.created)
        self.assertEqual(old.snapshot.schema_version,2)
        self.assertEqual(verify_snapshot(new.snapshot.folder).schema_version,3)
        restored=self.folder/"restored.db"
        restore_snapshot(new.snapshot.folder,restored)
        self.assertEqual(self.query("PRAGMA user_version",db=restored),[(3,)])
        self.assertEqual(self.query("PRAGMA journal_mode",db=restored),[("wal",)])

    def test_partial_v2_schema_stops_before_backup(self):
        self.write("ALTER TABLE employees ADD COLUMN position TEXT")
        with self.assertRaises(MigrationError):
            check_migration(self.db)
        with self.assertRaises(MigrationError):
            migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])
        self.assertFalse(list(self.folder.glob("*.pre_v3_*.db")))

    def test_partial_schema_rejected(self):
        migrate(self.db)
        self.write("DROP INDEX ux_employee_branch_code_nocase")
        with closing(get_connection(self.db,read_only=True)) as conn:
            self.assertFalse(supports_attendance_schema(conn))
        with self.assertRaises(MigrationError):
            check_migration(self.db)
        with self.assertRaises(AuthUnavailable):
            self.auth()


class RepositoryTests(Fixture):
    VERSION=3

    def test_transaction_and_scoped_revision(self):
        with closing(get_connection(self.db)) as conn:
            repo=EmployeeRepository(conn)
            with self.assertRaises(RuntimeError):
                repo.insert("b","e",DATA)
            conn.execute("BEGIN IMMEDIATE")
            e=repo.insert("b","e",normalize_employee(DATA))
            self.assertEqual(e.revision,1)
            self.assertIsNone(repo.get("other","e"))
            self.assertEqual(repo.get_by_code("b","e001"),e)
            self.assertEqual(repo.get_employee("b","e")["name"],e.name)  # old RFID API
            self.assertEqual(repo.search("b",keyword="직원").total,1)
            updated=repo.update("b","e",replace(e.as_input(),position="Manager"),expected_revision=1)
            self.assertEqual(updated.revision,2)
            with self.assertRaises(EmployeeConflict):
                repo.update("b","e",DATA,expected_revision=1)
            conn.rollback()
        self.assertEqual(self.query("SELECT count(*) FROM employees"),[(0,)])

    def test_db_constraints_duplicate_date_immutable_identity(self):
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','CODE','Fixture','2020-01-01')")
        invalid=(
            ("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e2','b','code','Other','2020-01-01')",()),
            ("INSERT OR REPLACE INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e','b','CODE','Other','2020-01-01')",()),
            ("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('e2','b','C2','Other','2026-02-30')",()),
            ("UPDATE employees SET employee_id='new',revision=revision+1 WHERE employee_id='e'",()),
            ("UPDATE employees SET name='Changed' WHERE employee_id='e'",()),
            ("UPDATE employees SET hired_on='2026-13-01',revision=revision+1 WHERE employee_id='e'",()),
            ("UPDATE employees SET status='RESIGNED',revision=revision+1 WHERE employee_id='e'",()),
            ("UPDATE employees SET position=' ',revision=revision+1 WHERE employee_id='e'",()),
        )
        for sql,args in invalid:
            with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):
                self.write(sql,args)
        self.assertEqual(self.query("SELECT employee_id,revision FROM employees"),[("e",1)])
        self.integrity()


class ValidationTests(unittest.TestCase):
    def test_validation_normalizes_text_phone_iso_dates(self):
        result=normalize_employee(EmployeeInput(" 001 ", " 홍길동 ", "2024-02-29",
                                                  " 01012345678 ", " 계약직 "))
        self.assertEqual((result.employee_code,result.name,result.phone,result.position),
                         ("001","홍길동","010-1234-5678","계약직"))
        self.assertIsNone(normalize_employee(replace(DATA,phone="",position="")).phone)
        self.assertEqual(normalize_employee(replace(DATA,status="ACTIVE",resigned_on="2027-01-01")).resigned_on,"2027-01-01")

    def test_invalid_fields(self):
        for field,value in (
            ("employee_code"," "),("employee_code","a"*65),("name","\x00"),("name"," "),
            ("phone","abc"),("phone","123"),("phone","+"+"0"*10),("phone","010--1234-5678"),("phone","(010-1234-5678"),
            ("position","a"*81),("hired_on","2026-2-01"),("hired_on","2026-02-29"),
            ("hired_on","20260201"),("resigned_on","2025-01-01"),("status","UNKNOWN"),
            ("status",[]),("status","RESIGNED"),
        ):
            with self.subTest(field=field,value=value),self.assertRaises(EmployeeValidationError):
                normalize_employee(replace(DATA,**{field:value}))


class ServiceTests(Fixture):
    VERSION=3

    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.service=EmployeeService(self.access)

    def employee_audits(self):
        return self.query("SELECT action,admin_id,target_id,before_json,after_json FROM audit_logs WHERE target_table='employees' ORDER BY rowid")

    def test_create_search_update_noop_audit_privacy(self):
        e=self.service.register(DATA)
        self.assertEqual(str(UUID(e.employee_id)),e.employee_id)
        self.assertEqual(e.phone,"010-1234-0000")
        self.assertEqual(self.service.get_by_code("e001"),e)
        self.assertEqual(self.service.search(keyword="fixture").items,(e,))
        self.assertEqual(self.service.search(keyword="010-1234").items,(e,))
        self.assertEqual(self.service.search(keyword="%").total,0)
        self.assertEqual(self.service.search(keyword="' OR 1=1 --").total,0)
        self.assertEqual(self.service.search(status="INACTIVE").total,0)
        self.assertEqual(self.service.update(e.employee_id,e.as_input(),expected_revision=1),e)
        changed=self.service.update(e.employee_id,replace(e.as_input(),name="Private Name",position="계약직"),expected_revision=1)
        self.assertEqual(changed.revision,2)
        self.assertEqual(changed.employee_id,e.employee_id)
        self.assertEqual(changed.created_at,e.created_at)
        rows=self.employee_audits()
        self.assertEqual([r[:3] for r in rows],[("CREATE",self.owner.admin_id,e.employee_id),("UPDATE",self.owner.admin_id,e.employee_id)])
        self.assertEqual(json.loads(rows[1][4])["_changed_fields"],["name","position"])
        for private in (DATA.name,DATA.phone,e.phone,"Private Name"):
            self.assertNotIn(private,repr(rows))
        with self.assertRaises(EmployeeConflict):
            self.service.update(e.employee_id,DATA,expected_revision=1)
        self.integrity()

    def test_case_duplicate_invalid_and_pagination(self):
        e=self.service.register(DATA)
        other=self.service.register(replace(DATA,employee_code="E002",status="INACTIVE"))
        with self.assertRaises(DuplicateEmployeeCode):
            self.service.register(replace(DATA,employee_code="e001"))
        with self.assertRaises(DuplicateEmployeeCode):
            self.service.update(other.employee_id,replace(other.as_input(),employee_code="e001"),expected_revision=1)
        with self.assertRaises(EmployeeValidationError):
            self.service.register(replace(DATA,phone="bad"))
        page=self.service.search(limit=1,offset=1)
        self.assertEqual((page.total,page.items),(2,(other,)))
        self.assertEqual(self.service.search(status="ACTIVE").items,(e,))
        for filters in ({"limit":True},{"limit":501},{"offset":-1},{"status":"bad"}):
            with self.assertRaises(EmployeeValidationError):
                self.service.search(**filters)
        self.assertEqual(len(self.employee_audits()),2)

    def test_general_admin_branch_scope_and_stale_session(self):
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        auth=self.auth("OTHER")
        ordinary=AdminSessionAccess(auth,auth.login("manager",NEW_PASSWORD))
        self.assertEqual(ordinary.session.role,ADMIN)
        service=EmployeeService(ordinary)
        e=self.service.register(DATA)
        other=service.register(DATA)  # same code, different branch
        self.assertEqual(service.search().items,(other,))
        self.assertEqual(self.service.search().items,(e,))
        with self.assertRaises(EmployeeNotFound):
            service.get(e.employee_id)
        with self.assertRaises(EmployeeNotFound):
            service.update(e.employee_id,DATA,expected_revision=1)
        member=next(a for a in self.access.list_admin_accounts() if a.username=="manager")
        self.access.set_admin_active(member.admin_id,is_active=False)
        with self.assertRaises(SessionRequired):
            service.search()
        self.assertEqual(len(self.employee_audits()),2)

    def test_no_session_expired_or_replaced_fail_closed(self):
        with self.assertRaises(SessionRequired):
            EmployeeService(None)
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.service.register(DATA)
        new=AdminSessionAccess(self.access.auth,self.access.auth.login("owner",PASSWORD))
        with self.assertRaises(SessionRequired):
            self.service.search()
        self.elapsed += 10
        with self.assertRaises(SessionRequired):
            EmployeeService(new).register(DATA)
        self.assertEqual(self.employee_audits(),[])

    def test_expiry_during_audit_rolls_back_employee_write(self):
        from app.services.audit_service import AuditService
        original=AuditService.track
        from contextlib import contextmanager
        @contextmanager
        def advance(audit,*args,**kwargs):
            with original(audit,*args,**kwargs):
                yield
            self.elapsed+=10
        with patch.object(AuditService,"track",advance):
            with self.assertRaises(SessionRequired):
                self.service.register(DATA)
        self.assertEqual(self.query("SELECT count(*) FROM employees"),[(0,)])
        self.assertEqual(self.employee_audits(),[])

    def test_audit_failure_rolls_back_employee_write(self):
        self.write("""CREATE TRIGGER reject_employee_audit BEFORE INSERT ON audit_logs
            WHEN NEW.target_table='employees' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(EmployeeUnavailable):
            self.service.register(DATA)
        self.assertEqual(self.query("SELECT count(*) FROM employees"),[(0,)])
        self.assertEqual(self.employee_audits(),[])
        self.write("DROP TRIGGER reject_employee_audit")
        e=self.service.register(DATA)
        self.assertEqual(e.revision,1)

    def test_concurrent_same_code_single_success(self):
        other_auth=self.auth()
        other=EmployeeService(AdminSessionAccess(other_auth,other_auth.login("owner",PASSWORD)))
        def register(service):
            try:
                return service.register(DATA).employee_id
            except DuplicateEmployeeCode:
                return "duplicate"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(register,(self.service,other)))
        self.assertEqual(results.count("duplicate"),1)
        self.assertEqual(self.query("SELECT count(*) FROM employees"),[(1,)])
        self.assertEqual(len(self.employee_audits()),1)

    def test_rfid_open_record_and_resignation_guards(self):
        e=self.service.register(DATA)
        self.assign(e.employee_id,self.owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        with self.assertRaises(EmployeeStateError):
            self.service.update(e.employee_id,replace(e.as_input(),status="INACTIVE"),expected_revision=1)
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        with self.assertRaises(EmployeeStateError):
            self.service.update(e.employee_id,replace(e.as_input(),status="RESIGNED",resigned_on="2026-12-29"),expected_revision=1)
        with self.assertRaises(EmployeeStateError):
            self.service.update(e.employee_id,replace(e.as_input(),hired_on="2027-01-01"),expected_revision=1)
        self.write("""UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason='Test return'
            WHERE assignment_id='as'""",(NOW+800,self.owner.admin_id))
        updated=self.service.update(e.employee_id,replace(e.as_input(),status="RESIGNED",resigned_on="2026-12-29"),expected_revision=1)
        self.assertEqual(updated.status,"RESIGNED")
        self.assertEqual(self.query("SELECT employee_id,status FROM attendance_records"),[(e.employee_id,"COMPLETED")])
        self.integrity()


class LegacyServiceTests(Fixture):
    def test_v2_admin_still_authenticates_but_employee_management_requires_migration(self):
        _,access=self.setup_admin()
        with self.assertRaises(EmployeeUnavailable):
            EmployeeService(access).search()
        self.assertEqual(access.require_session().role,SUPER_ADMIN)
        self.assertEqual(self.query("PRAGMA user_version"),[(2,)])


if __name__ == "__main__":
    unittest.main()
