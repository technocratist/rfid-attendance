"""STEP 19.14.2.7: date-specific contracts and calendar drafts."""
from dataclasses import replace
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

from app.database.admin_roles_migration import MigrationError
from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.database.variable_schedule_migration import check_migration, migrate
from app.gui.variable_schedule_draft import VariableDraft, month_cells, valid_period
from app.gui.employment_term_policy import prepare_term
from app.models.employment_term import (EmploymentTermValidationError, EmploymentTermUnavailable,
                                        EmploymentTermConflict, EmploymentTermStateError)
from app.services.variable_schedule_policy import parse_shift
from app.services.employment_term_policy import normalize_term
from app.services.employment_term_service import EmploymentTermService
from app.services.employee_service import EmployeeService
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.backup_service import create_snapshot, verify_snapshot
from test_admin_employee_management import Fixture, NOW
from test_admin_employment_terms import PROFILE
from test_admin_employment_conditions import FIXED, VALUES
from test_admin_login import tk, PASSWORD

JAN = parse_shift("2027-01-07","18:00","23:00","20:00","20:30")
FEB = parse_shift("2027-02-01","22:00","06:00","01:00","01:30")
DATA = replace(FIXED, schedule_type="VARIABLE", weekly_contract_days=None,
               weekly_contract_seconds=None, daily_scheduled_seconds=None,
               daily_break_seconds=None, variable_shifts=(JAN,FEB))


class CalendarPolicyTests(unittest.TestCase):
    def test_month_cells_and_leap_year(self):
        self.assertEqual(month_cells(2027,1)[:7],(0,0,0,0,0,1,2))
        self.assertIn(29,month_cells(2028,2))
        self.assertEqual(len(month_cells(2027,1)),42)
        self.assertIsNone(valid_period("2027-01-01","2026-12-31",False))

    def test_per_day_totals_and_overnight(self):
        self.assertEqual(JAN.net_seconds,16200)
        self.assertEqual(FEB.net_seconds,27000)
        self.assertEqual(FEB.break_start_minute,1500)
        self.assertEqual(normalize_term(replace(DATA,variable_shifts=(FEB,JAN))),DATA)
        self.assertIsNone(normalize_term(DATA).weekly_contract_seconds)

    def test_validation(self):
        for rows in ((JAN,JAN),(parse_shift("2027-04-01","10:00","11:00"),),
                     (FEB,parse_shift("2027-02-02","05:00","10:00")),
                     (replace(JAN,break_end_minute=None),),
                     (replace(JAN,work_start_minute=True),)):
            with self.subTest(rows=rows),self.assertRaises(EmploymentTermValidationError):
                normalize_term(replace(DATA,variable_shifts=rows))
        with self.assertRaises(EmploymentTermValidationError):
            normalize_term(replace(FIXED,variable_shifts=(JAN,)))

    def test_draft_persists_across_months_and_revisions(self):
        draft=VariableDraft((JAN,FEB))
        period=("2027-01-01","2027-03-31")
        self.assertEqual(draft.month_totals(2027,1,period),(1,16200,0))
        self.assertEqual(draft.month_totals(2027,2,period),(1,27000,0))
        draft.set("2027-01-28",("18:00","","",""))
        self.assertEqual(draft.month_totals(2027,1,period),(2,None,1))
        with self.assertRaises(EmploymentTermValidationError):
            draft.collect(period,"correct")
        draft.set("2027-01-28")
        self.assertEqual(draft.collect(period,"new"),(JAN,FEB))
        self.assertEqual(draft.collect(("2027-02-01","2027-03-31"),"change"),(FEB,))
        with self.assertRaises(EmploymentTermValidationError):
            draft.collect(("2027-02-01","2027-03-31"),"correct")
        draft.set(JAN.work_date,("18:00","22:00","",""))
        with self.assertRaises(EmploymentTermValidationError):
            draft.collect(("2027-02-01","2027-03-31"),"change")

    def test_prepare_variable_data(self):
        row=prepare_term("new",wage="12000",start="2027-01-01",last_day="2027-03-31",
                         indefinite=False, conditions=VALUES|dict(schedule_type="변동근무",uniform=False,
                         weekly_contract_days="",weekly_contract_seconds=""),variable_shifts=(JAN,FEB))
        self.assertEqual(row.variable_shifts,(JAN,FEB))
        self.assertIsNone(row.weekly_contract_seconds)
        self.assertIsNone(row.work_weekday_mask)


class MigrationTests(Fixture):
    VERSION=6
    def test_migration_preserves_rows_and_backup(self):
        _,access=self.setup_admin()
        employee=EmployeeService(access).register(PROFILE)
        service=EmploymentTermService(access)
        original=service.register(employee.employee_id,FIXED)
        with self.assertRaises(EmploymentTermUnavailable):
            service.update(original.term_id,DATA,expected=original)
        tables=[r[0] for r in self.query("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before={t:self.query(f"SELECT * FROM {t} ORDER BY rowid") for t in tables}
        self.assertEqual(check_migration(self.db),(6,1))
        result=migrate(self.db)
        self.assertTrue(result.migrated)
        self.assertEqual(self.query("PRAGMA user_version",db=result.backup),[(6,)])
        self.assertEqual(self.query("PRAGMA user_version"),[(7,)])
        for table,rows in before.items():
            self.assertEqual(self.query(f"SELECT * FROM {table} ORDER BY rowid"),rows)
            self.assertEqual(self.query(f"SELECT * FROM {table} ORDER BY rowid",db=result.backup),rows)
        self.assertEqual(service.get(original.term_id),original)
        self.assertTrue(service.overview(employee.employee_id).supports_variable_schedule)
        self.assertEqual(service.update(original.term_id,DATA,expected=original).as_input(),DATA)
        fresh=self.folder/"fresh.db"
        from test_admin_roles_v2 import create_db
        create_db(fresh,7)
        sql="SELECT type,name,sql FROM sqlite_schema WHERE name LIKE '%variable_shift%' ORDER BY name"
        self.assertEqual(self.query(sql),self.query(sql,db=fresh))
        self.assertFalse(migrate(self.db).migrated)
        self.integrity()

    def test_failed_ddl_rolls_back(self):
        from app.database.variable_schedule_schema import VARIABLE_SCHEDULE_SQL
        with patch("app.database.variable_schedule_migration.VARIABLE_SCHEDULE_SQL",VARIABLE_SCHEDULE_SQL+("bad SQL",)):
            with self.assertRaises(sqlite3.Error):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(6,)])
        self.assertEqual(self.query("SELECT name FROM sqlite_schema WHERE name LIKE '%variable_shift%'"),[])
        self.assertEqual(len(list(self.folder.glob("*.pre_v7_*.db"))),1)
        self.integrity()


class V7Tests(Fixture):
    VERSION=7
    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.employee=EmployeeService(self.access).register(PROFILE)
        self.service=EmploymentTermService(self.access)

    def test_register_correct_change_and_audit(self):
        original=self.service.register(self.employee.employee_id,DATA)
        self.assertEqual(self.service.get(original.term_id).as_input(),DATA)
        altered=replace(DATA,variable_shifts=(JAN,parse_shift(FEB.work_date,"20:00","06:00","01:00","01:30")))
        corrected=self.service.update(original.term_id,altered,expected=original)
        with self.assertRaises(EmploymentTermConflict):
            self.service.update(original.term_id,DATA,expected=original)
        successor=replace(altered,effective_from="2027-02-01",variable_shifts=(altered.variable_shifts[1],),hourly_wage_krw=13000)
        second=self.service.change(original.term_id,successor,expected=corrected)
        self.assertEqual(self.service.get(original.term_id).variable_shifts,(JAN,))
        self.assertEqual(second.as_input(),successor)
        third=self.service.renew(second.term_id,replace(successor,effective_from="2027-04-01",effective_to=None,variable_shifts=()),expected=second)
        self.assertEqual(third.variable_shifts,())
        rows=AdminAuditQueryService(self.access).load(AuditQuery(category="employment_terms")).rows
        self.assertIn("2027-01-07"," ".join(r.detail for r in rows))
        self.integrity()

    def test_invalid_direct_sql_and_cross_contract_overlap(self):
        first=self.service.register(self.employee.employee_id,replace(DATA,effective_to="2027-02-02"))
        for changes in ("work_date='2027-02-30'", "work_date='2026-12-31'",
                        "break_end_minute=NULL","work_end_minute=1"):
            with self.subTest(changes=changes),self.assertRaises(sqlite3.IntegrityError):
                self.write("UPDATE employment_variable_shifts SET "+changes)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write("UPDATE employment_terms SET effective_to='2027-02-01'")
        with self.assertRaises(EmploymentTermUnavailable):
            self.service.register(self.employee.employee_id,replace(DATA,effective_from="2027-02-02",
                variable_shifts=(parse_shift("2027-02-02","05:00","10:00"),)))
        self.assertEqual(self.service.get(first.term_id).variable_shifts,(JAN,FEB))
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(1,)])
        self.integrity()

    def test_final_payroll_blocks_date_only_change(self):
        original=self.service.register(self.employee.employee_id,DATA)
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
                    calc_rule_version,input_snapshot_json) VALUES('p','b',?,'2027-01-01','2027-02-01','test','{}')""",
                   (self.employee.employee_id,))
        self.write("UPDATE payroll SET status='FINAL',finalized_at=?,finalized_by=? WHERE payroll_id='p'",(NOW,self.owner.admin_id))
        with self.assertRaises(EmploymentTermStateError):
            self.service.update(original.term_id,replace(DATA,variable_shifts=(FEB,)),expected=original)
        self.assertEqual(self.service.get(original.term_id),original)

    def test_rfid_backup_and_schema(self):
        self.service.register(self.employee.employee_id,DATA)
        self.assign(self.employee.employee_id,self.owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        result=create_snapshot(self.db,self.folder/"backups")
        self.assertEqual(verify_snapshot(result.snapshot.folder).schema_version,7)
        with closing(get_connection(self.db)) as conn:
            self.assertTrue(supports_attendance_schema(conn))
            conn.execute("DROP TRIGGER tr_variable_shift_update")
            self.assertFalse(supports_attendance_schema(conn))


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealGuiTests(Fixture):
    VERSION=7
    def test_calendar_switch_month_and_save(self):
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        errors=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        self.addCleanup(lambda:self.assertFalse(errors))
        _,access=self.setup_admin()
        employee=EmployeeService(access).register(PROFILE)
        auth=access.auth
        auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        controller=AuthController(root,auth,initial="employees",context=AdminContext(AdminSettings(self.db,"BR"),auth))
        self.addCleanup(controller.close)
        self.assertIsNone(controller.submit_login("owner",PASSWORD))
        root.update()
        page=controller.app.pages["employees"]
        page.table.tree.selection_set(employee.employee_id)
        root.update()
        self.assertTrue(page.open_terms())
        panel=page.terms_view
        self.assertTrue(panel.open_new())
        form=panel.form
        form.values["hourly_wage_krw"].set("12000")
        form.values["effective_from"].set("2027-01-01")
        form.values["effective_to"].set("2027-03-31")
        form.condition_values["schedule_type"].set("변동근무")
        root.update()
        calendar=form.variable_calendar
        for shift,clocks in ((JAN,("18:00","23:00","20:00","20:30")),(FEB,("22:00","06:00","01:00","01:30"))):
            calendar.select(shift.work_date)
            calendar.enabled.set(True)
            for var,value in zip(calendar.clock_vars,clocks):
                var.set(value)
            if shift==JAN:
                calendar.move(1)
        self.assertEqual(calendar.count_label.cget("text"),"월간 근무일수 1일")
        calendar.move(-1)
        calendar.select(JAN.work_date)
        self.assertEqual(calendar.clock_vars[0].get(),"18:00")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
        self.assertEqual(self.query("SELECT work_date FROM employment_variable_shifts ORDER BY work_date"),[(JAN.work_date,),(FEB.work_date,)])
        self.assertFalse(errors)
