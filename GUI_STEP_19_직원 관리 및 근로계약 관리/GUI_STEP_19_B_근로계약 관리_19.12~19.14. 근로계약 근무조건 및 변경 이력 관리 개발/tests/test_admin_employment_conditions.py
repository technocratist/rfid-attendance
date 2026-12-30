"""STEP 19.12–14: conditions, migration, history and restricted audit view."""
from contextlib import closing
from dataclasses import replace
from datetime import date
import json
import sqlite3
import unittest
from unittest.mock import patch

from app.database.connection import get_connection
from app.database.employment_conditions_migration import migrate, check_migration
from app.database.admin_roles_migration import MigrationError
from app.database.schema_versions import supports_attendance_schema
from app.gui.employment_term_policy import prepare_term, parse_conditions, duration_label
from app.models.auth import AdminPermissionDenied, SessionRequired
from app.models.employment_term import (
    EmploymentTermValidationError, EmploymentTermUnavailable, EmploymentTermStateError,
    EmploymentTermConflict,
)
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.services.employment_term_policy import normalize_term
from app.services.employment_term_service import EmploymentTermService
from test_admin_employee_management import Fixture, NOW
from test_admin_employment_terms import TERM, PROFILE
from test_admin_login import NEW_PASSWORD, PASSWORD, tk

FIXED = replace(TERM, daily_scheduled_seconds=19800, daily_break_seconds=1800,
                conditions_confirmed=1)
VALUES = dict(schedule_type="고정근무", weekly_contract_days="3",
              weekly_contract_seconds="", uniform=True, daily_scheduled_seconds="05:30",
              daily_break_seconds="00:30", normal_worker_days_per_week="5",
              week_start_weekday="월", weekly_rest_weekday="일")


class ConditionPolicyTests(unittest.TestCase):
    def test_uniform_daily_break_and_weekly_calculation(self):
        data = prepare_term("new", wage="12000", start="2027-01-01",
                            last_day="2027-03-31", indefinite=False, conditions=VALUES)
        self.assertEqual((data.daily_scheduled_seconds, data.daily_break_seconds,
                          data.weekly_contract_seconds, data.weekly_contract_days),
                         (19800, 1800, 54000, 3))
        self.assertEqual(data.conditions_confirmed, 1)
        self.assertEqual(duration_label(54000), "15:00")

    def test_invalid_uniform_direct_fixed_and_duration(self):
        for change in ({"daily_break_seconds":"05:30"}, {"daily_break_seconds":"06:00"},
                       {"daily_scheduled_seconds":"25:00"}, {"weekly_contract_days":""},
                       {"daily_break_seconds":"abc"}, {"schedule_type":""},
                       {"uniform":False,"weekly_contract_seconds":"41:00"},
                       {"uniform":False,"weekly_contract_seconds":""},
                       {"uniform":False,"weekly_contract_seconds":"15:75"}):
            with self.subTest(change=change), self.assertRaises(EmploymentTermValidationError):
                normalize_term(replace(TERM, **parse_conditions(VALUES | change)))
        for change in (dict(daily_break_seconds=None), dict(weekly_contract_seconds=1),
                       dict(conditions_confirmed=0), dict(conditions_confirmed=True)):
            with self.subTest(change=change), self.assertRaises(EmploymentTermValidationError):
                normalize_term(replace(FIXED, **change))

    def test_variable_unknown_and_unequal_daily(self):
        base = VALUES | dict(schedule_type="변동근무", uniform=False,
                             weekly_contract_seconds="", weekly_contract_days="")
        data = normalize_term(replace(TERM, **parse_conditions(base)))
        self.assertIsNone(data.weekly_contract_seconds)
        self.assertIsNone(data.daily_scheduled_seconds)
        with self.assertRaises(EmploymentTermValidationError):
            normalize_term(replace(TERM, **parse_conditions(base | {"weekly_contract_days":"2"})))
        data = normalize_term(replace(TERM, **parse_conditions(VALUES | {
            "uniform":False,"weekly_contract_seconds":"17:30"})))
        self.assertEqual(data.weekly_contract_seconds, 63000)
        self.assertIsNone(data.daily_break_seconds)


class MigrationTests(Fixture):
    VERSION = 4

    def test_migrate_existing_data_backup_idempotency_and_old_api(self):
        _, access = self.setup_admin()
        employee = EmployeeService(access).register(PROFILE)
        service = EmploymentTermService(access)
        term = service.register(employee.employee_id, TERM)
        with self.assertRaises(EmploymentTermUnavailable):
            service.update(term.term_id, FIXED, expected=term)
        original = self.query("SELECT * FROM employment_terms")
        logs = self.query("SELECT * FROM audit_logs")
        self.assertEqual(check_migration(self.db), (4,1))
        result = migrate(self.db)
        self.assertTrue(result.migrated)
        self.assertEqual(self.query("PRAGMA user_version"), [(5,)])
        self.assertEqual(self.query("SELECT * FROM employment_terms", db=result.backup), original)
        self.assertEqual(self.query("SELECT * FROM employment_terms")[0], original[0]+(None,None,0))
        self.assertEqual(self.query("SELECT * FROM audit_logs"), logs)
        self.assertEqual(service.get(term.term_id), term)
        self.assertTrue(service.overview(employee.employee_id).supports_conditions)
        confirmed = service.update(term.term_id,FIXED,expected=term)
        self.assertTrue(confirmed.recurring_pattern_enabled)
        self.assertFalse(migrate(self.db).migrated)
        self.integrity()
        with closing(get_connection(self.db,read_only=True)) as conn:
            self.assertTrue(supports_attendance_schema(conn))

    def test_partial_migration_refused(self):
        self.write("ALTER TABLE employment_terms ADD COLUMN daily_break_seconds INTEGER")
        with self.assertRaises(MigrationError):
            migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(4,)])

    def test_backup_failure_no_schema_change(self):
        with patch("app.database.employment_conditions_migration._backup",side_effect=OSError("denied")):
            with self.assertRaises(OSError):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(4,)])
        self.assertNotIn("conditions_confirmed", [r[1] for r in self.query("PRAGMA table_info(employment_terms)")])


class ConditionsServiceTests(Fixture):
    VERSION = 5

    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.e=EmployeeService(self.access).register(PROFILE).employee_id
        self.service=EmploymentTermService(self.access)

    def test_change_and_renew_preserve_versions(self):
        first=self.service.register(self.e,FIXED)
        self.assertEqual(first.daily_net_seconds,18000)
        self.assertTrue(first.weekly_conditions_ready)
        second=self.service.change(first.term_id,replace(FIXED,effective_from="2027-02-01",
            schedule_type="VARIABLE",hourly_wage_krw=13000),expected=first)
        self.assertFalse(second.recurring_pattern_enabled)
        self.assertEqual(self.service.applicable(self.e,"2027-01-31").hourly_wage_krw,12000)
        self.assertEqual(self.service.applicable(self.e,"2027-02-01"),second)
        third=self.service.renew(second.term_id,replace(FIXED,effective_from="2027-04-01",
            effective_to=None,hourly_wage_krw=14000),expected=second)
        self.assertEqual(self.service.applicable(self.e,"2027-04-01"),third)
        self.assertEqual(len(self.service.history(self.e).items),3)
        with self.assertRaises(EmploymentTermConflict):
            self.service.change(first.term_id,replace(FIXED,effective_from="2027-01-15"),expected=first)
        self.integrity()

    def test_renew_overlap_closes_previous_and_failed_audit_rolls_back(self):
        first=self.service.register(self.e,FIXED)
        details=replace(FIXED,effective_from="2027-03-01",effective_to="2027-06-01")
        # audit append failure after old term mutation must roll back both terms.
        with patch("app.repositories.audit_repository.AuditRepository.append",side_effect=sqlite3.OperationalError):
            with self.assertRaises(EmploymentTermUnavailable):
                self.service.renew(first.term_id,details,expected=first)
        self.assertEqual(self.service.history(self.e).items,(first,))
        renewed=self.service.renew(first.term_id,details,expected=first)
        self.assertEqual(self.service.get(first.term_id).effective_to,"2027-03-01")
        self.assertEqual(renewed.effective_to,"2027-06-01")

    def test_final_payroll_blocks_conditions_change(self):
        first=self.service.register(self.e,FIXED)
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
                      calc_rule_version,input_snapshot_json) VALUES('p','b',?,'2027-01-01','2027-02-01','test','{}')""",(self.e,))
        self.write("UPDATE payroll SET status='FINAL',finalized_at=?,finalized_by=? WHERE payroll_id='p'",
                   (NOW,self.owner.admin_id))
        with self.assertRaises(EmploymentTermStateError):
            self.service.update(first.term_id,replace(FIXED,daily_break_seconds=3600,
                weekly_contract_seconds=48600),expected=first)
        self.assertEqual(self.service.get(first.term_id),first)

    def test_v5_backup_and_rfid_attendance(self):
        from app.services.backup_service import create_snapshot, verify_snapshot
        term=self.service.register(self.e,FIXED)
        self.assign(self.e,self.owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        result=create_snapshot(self.db,self.folder/"backups")
        self.assertEqual(verify_snapshot(result.snapshot.folder).schema_version,5)
        self.assertEqual(self.service.get(term.term_id),term)
        self.integrity()

    def test_db_guards_and_audit_view_redaction_permission(self):
        first=self.service.register(self.e,FIXED)
        for sql in ("UPDATE employment_terms SET daily_break_seconds=19800",
                    "UPDATE employment_terms SET daily_scheduled_seconds=NULL",
                    "UPDATE employment_terms SET weekly_contract_seconds=1",
                    "UPDATE employment_terms SET conditions_confirmed=0"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.write(sql)
        self.service.change(first.term_id,replace(FIXED,effective_from="2027-02-01",hourly_wage_krw=13000),expected=first)
        query=AuditQuery(category="employment_terms")
        result=AdminAuditQueryService(self.access).load(query)
        self.assertEqual(len(result.rows),3)
        detail=" ".join(row.detail for row in result.rows)
        self.assertIn("05:30",detail)
        self.assertIn("00:30",detail)
        self.assertIn("13,000원",detail)
        self.assertNotIn("private note",detail)
        self.assertEqual(len(AdminAuditQueryService(self.access).load(replace(query, action="CREATE")).rows),2)
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        self.access.auth.logout()
        normal=AdminSessionAccess(self.access.auth,self.access.auth.login("manager",NEW_PASSWORD))
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(normal).load(query)
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            EmploymentTermService(normal).register(self.e,FIXED)


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealConditionsGuiTests(Fixture):
    VERSION=5

    def test_real_window_conditions_change_renew_and_audit(self):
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
        controller=AuthController(root,auth,initial="employees",
                                  context=AdminContext(AdminSettings(self.db,"BR"),auth))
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
        for key,value in VALUES.items():
            if key=="uniform": form.uniform.set(value)
            else: form.condition_values[key].set(value)
        form._sync_conditions()
        self.assertEqual(form.condition_values["weekly_contract_seconds"].get(),"15:00")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
            root.update()
            self.assertTrue(panel.open_change())
            panel.form.values["effective_from"].set("2027-02-01")
            panel.form.condition_values["schedule_type"].set("변동근무")
            self.assertTrue(panel.save())
            root.update()
            self.assertTrue(panel.open_renew())
            panel.form.values["effective_from"].set("2027-04-01")
            panel.form.indefinite.set(True)
            panel.form.sync_end_state()
            self.assertTrue(panel.save())
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(3,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE target_table='employment_terms'"),[(4,)])
        self.assertTrue(controller.app.show_page("audit"))
        audit=controller.app.pages["audit"]
        audit.category.set("근로계약 관리")
        audit.search_button.invoke()
        root.update()
        ids=audit.table.tree.get_children()
        self.assertEqual(len(ids),4)
        audit.table.tree.selection_set(ids[0])
        root.update()
        self.assertIn("근로계약",audit.detail_text.get("1.0","end"))
