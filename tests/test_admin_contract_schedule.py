"""STEP 19.14.2.1–6: fixed clock intervals, v6 migration and authenticated GUI path."""
from contextlib import closing
from dataclasses import replace
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.database.admin_roles_migration import MigrationError
from app.database.connection import get_connection
from app.database.contract_schedule_migration import check_migration, migrate
from app.database.schema_versions import supports_attendance_schema
from app.gui.employment_term_policy import prepare_term, weekly_label
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS, clock_label, weekday_label
from app.models.employment_term import EmploymentTermStateError, EmploymentTermUnavailable, EmploymentTermValidationError
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.backup_service import create_snapshot, verify_snapshot
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.services.employee_service import EmployeeService
from app.services.employment_term_policy import normalize_term
from app.services.employment_term_service import EmploymentTermService
from test_admin_employee_management import Fixture, NOW
from test_admin_employment_conditions import FIXED, VALUES
from test_admin_employment_revision_gui import make_form
from test_admin_employment_term_gui import term_snapshot
from test_admin_employment_terms import PROFILE
from test_admin_login import PASSWORD, tk

MASK = (1 << 0) | (1 << 3) | (1 << 4)
DETAILS = parse_fixed_schedule(MASK, "10:00", "17:00", "13:00", "14:00")
TERM = replace(FIXED, **DETAILS)
CLOCK_VALUES = VALUES | dict(schedule_details=True, work_weekday_mask=MASK,
                            work_start_minute="10:00", work_end_minute="17:00",
                            break_start_minute="13:00", break_end_minute="14:00")


class ClockPolicyTests(unittest.TestCase):
    def test_daytime_calculation_and_comparator_separation(self):
        data = prepare_term("new", wage="12000", start="2027-01-01",
                            last_day="2027-03-31", indefinite=False, conditions=CLOCK_VALUES)
        self.assertEqual((data.daily_scheduled_seconds, data.daily_break_seconds,
                          data.weekly_contract_seconds,data.weekly_contract_days), (25200,3600,64800,3))
        self.assertEqual(data.normal_worker_days_per_week,5)
        self.assertEqual(weekday_label(data.work_weekday_mask),"3일 · 월 / 목 / 금")
        self.assertEqual(weekly_label(term_snapshot(data)),"18:00 / 3일 / 월·목·금")

    def test_weekly_column_compact_labels_and_legacy_fallbacks(self):
        data = replace(FIXED, **parse_fixed_schedule(7, "10:00", "17:00", "13:00", "13:30"))
        self.assertEqual(weekly_label(term_snapshot(data)), "19:30 / 3일 / 월·화·수")
        self.assertEqual(weekly_label(term_snapshot(FIXED)), "15:00 / 3일")
        variable = replace(FIXED, schedule_type="VARIABLE", weekly_contract_seconds=None,
                           weekly_contract_days=None, daily_scheduled_seconds=None,
                           daily_break_seconds=None)
        self.assertEqual(weekly_label(term_snapshot(variable)), "미확정")
        self.assertEqual(weekly_label(term_snapshot(replace(FIXED, schedule_type="VARIABLE"))),
                         "15:00 / 3일")
        self.assertEqual(weekly_label(term_snapshot(replace(data, work_weekday_mask=0))),
                         "19:30 / 요일 미등록")
        self.assertEqual(weekday_label(7), "3일 · 월 / 화 / 수")

    def test_overnight_break_and_no_break(self):
        detail=parse_fixed_schedule(1,"22:00","06:00","01:00","01:30")
        self.assertEqual((detail["work_end_minute"],detail["break_start_minute"],detail["break_end_minute"]),
                         (1800,1500,1530))
        self.assertEqual(clock_label(detail["work_end_minute"]),"익일 06:00")
        self.assertEqual(detail["weekly_contract_seconds"],27000)
        crossing=parse_fixed_schedule(1,"22:00","06:00","23:30","00:30")
        self.assertEqual(crossing["daily_break_seconds"],3600)
        self.assertEqual(crossing["break_end_minute"],1470)
        none=parse_fixed_schedule(1,"20:00","00:00")
        self.assertEqual(none["work_end_minute"],1440)
        self.assertEqual(none["daily_break_seconds"],0)
        self.assertIsNone(none["break_start_minute"])

    def test_boundary_and_invalid_inputs(self):
        self.assertEqual(parse_fixed_schedule(1,"00:00","08:00","00:00","00:30")["daily_break_seconds"],1800)
        for args in ((0,"10:00","17:00"), (128,"10:00","17:00"),
                     (True,"10:00","17:00"), (1,"24:00","17:00"),
                     (1,"9:00","17:00"), (1,"10:00","10:00"),
                     (1,"10:00","17:00","12:00",""), (1,"10:00","17:00","","12:00"),
                     (1,"10:00","17:00","13:00","13:00"),
                     (1,"10:00","17:00","09:00","10:00"),
                     (1,"10:00","17:00","16:00","18:00"),
                     (1,"10:00","17:00","10:00","17:00"),
                     (1,"22:00","06:00","08:00","09:00"),
                     (127,"10:00","18:00")):
            with self.subTest(args=args), self.assertRaises(EmploymentTermValidationError):
                parse_fixed_schedule(*args)

    def test_direct_service_dto_requires_matching_aggregates(self):
        self.assertEqual(normalize_term(TERM),TERM)
        for changes in (dict(work_weekday_mask=None),dict(work_start_minute=None),
                        dict(work_end_minute=600),dict(break_end_minute=None),
                        dict(work_weekday_mask=True),dict(weekly_contract_days=2),
                        dict(schedule_type="VARIABLE"),dict(conditions_confirmed=0),
                        dict(work_start_minute=0),dict(break_end_minute=900)):
            with self.subTest(changes=changes), self.assertRaises(EmploymentTermValidationError):
                normalize_term(replace(TERM,**changes))

    def test_legacy_and_variable_are_not_assigned_guessed_times(self):
        legacy = normalize_term(FIXED)
        self.assertIsNone(legacy.work_weekday_mask)
        result=prepare_term("new",wage="12000",start="2027-01-01",last_day="2027-03-31",indefinite=False,
                            conditions=CLOCK_VALUES | dict(schedule_details=False, schedule_type="변동근무",
                                                           uniform=False,weekly_contract_days="",weekly_contract_seconds=""))
        self.assertTrue(all(getattr(result,k) is None for k in SCHEDULE_DETAIL_FIELDS))
        self.assertIsNone(result.weekly_contract_seconds)


class MigrationTests(Fixture):
    VERSION=5

    def test_preserve_old_data_backup_and_v5_api_then_v6(self):
        _,access=self.setup_admin()
        emp=EmployeeService(access).register(PROFILE)
        service=EmploymentTermService(access)
        original=service.register(emp.employee_id,FIXED)
        with self.assertRaises(EmploymentTermUnavailable):
            service.update(original.term_id,TERM,expected=original)
        tables=[r[0] for r in self.query("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before={t:self.query(f"SELECT * FROM {t} ORDER BY rowid") for t in tables}
        self.assertEqual(check_migration(self.db),(5,1))
        self.assertEqual(self.query("PRAGMA user_version"),[(5,)])
        result=migrate(self.db)
        self.assertTrue(result.migrated)
        self.assertTrue(result.backup.is_file())
        self.assertEqual(self.query("PRAGMA user_version",db=result.backup),[(5,)])
        for table,rows in before.items():
            self.assertEqual(self.query(f"SELECT * FROM {table} ORDER BY rowid", db=result.backup),rows)
            self.assertEqual(self.query(f"SELECT * FROM {table} ORDER BY rowid"),
                             [r+(None,)*5 for r in rows] if table=="employment_terms" else rows)
        self.assertEqual(service.get(original.term_id),original)
        self.assertTrue(service.overview(emp.employee_id).supports_schedule_details)
        self.assertEqual(service.update(original.term_id,TERM,expected=original).as_input(),TERM)
        self.assertFalse(migrate(self.db).migrated)
        self.integrity()

    def test_partial_schema_and_failed_backup(self):
        with patch("app.database.contract_schedule_migration._backup",side_effect=OSError):
            with self.assertRaises(OSError):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(5,)])
        self.write("ALTER TABLE employment_terms ADD COLUMN work_weekday_mask INTEGER")
        with self.assertRaises(MigrationError):
            migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(5,)])

    def test_ddl_error_rolls_back_and_keeps_independent_backup(self):
        from app.database.contract_schedule_schema import SCHEDULE_COLUMNS_SQL
        with patch("app.database.contract_schedule_migration.SCHEDULE_COLUMNS_SQL",
                   SCHEDULE_COLUMNS_SQL + ("not valid SQL",)):
            with self.assertRaises(sqlite3.Error):
                migrate(self.db)
        self.assertEqual(self.query("PRAGMA user_version"),[(5,)])
        self.assertNotIn("work_weekday_mask",[r[1] for r in self.query("PRAGMA table_info(employment_terms)")])
        backups=list(self.folder.glob("*.pre_v6_*.db"))
        self.assertEqual(len(backups),1)
        self.assertEqual(self.query("PRAGMA user_version",db=backups[0]),[(5,)])
        self.integrity()


class V6IntegrationTests(Fixture):
    VERSION=6

    def setUp(self):
        super().setUp()
        self.owner,self.access=self.setup_admin()
        self.employee=EmployeeService(self.access).register(PROFILE)
        self.service=EmploymentTermService(self.access)

    def test_new_change_renew_keep_old_weekdays_and_audit(self):
        original=self.service.register(self.employee.employee_id,TERM)
        second_data=replace(TERM,effective_from="2027-02-01",**parse_fixed_schedule(5,"22:00","06:00","01:00","01:30"))
        second=self.service.change(original.term_id,second_data,expected=original)
        old=self.service.get(original.term_id)
        self.assertEqual(old.as_input(),replace(TERM,effective_to="2027-02-01"))
        self.assertEqual(second.as_input(),second_data)
        third=self.service.renew(second.term_id,replace(second_data,effective_from="2027-04-01",effective_to=None),expected=second)
        self.assertEqual(third.work_end_minute,1800)
        result=AdminAuditQueryService(self.access).load(AuditQuery(category="employment_terms"))
        self.assertIn("익일 06:00"," ".join(r.detail for r in result.rows))
        self.assertIn("월 / 목 / 금"," ".join(r.detail for r in result.rows))
        self.integrity()

    def test_sql_guards_and_malformed_schema(self):
        self.service.register(self.employee.employee_id,TERM)
        for change in ("work_weekday_mask=0","work_weekday_mask=NULL","work_weekday_mask=1",
                       "work_start_minute=NULL","work_end_minute=601","break_end_minute=NULL",
                       "break_start_minute=1","break_end_minute=1200","schedule_type='VARIABLE'",
                       "daily_scheduled_seconds=30000","weekly_contract_seconds=0"):
            with self.subTest(change=change), self.assertRaises(sqlite3.IntegrityError):
                self.write("UPDATE employment_terms SET "+change)
        with closing(get_connection(self.db)) as conn:
            self.assertTrue(supports_attendance_schema(conn))
            conn.execute("DROP TRIGGER tr_contract_schedule_update")
            self.assertFalse(supports_attendance_schema(conn))

    def test_final_payroll_blocks_clock_only_change(self):
        original=self.service.register(self.employee.employee_id,TERM)
        self.write("""INSERT INTO payroll(payroll_id,branch_id,employee_id,period_start,period_end,
                      calc_rule_version,input_snapshot_json) VALUES('p','b',?,'2027-01-01','2027-02-01','test','{}')""",
                   (self.employee.employee_id,))
        self.write("UPDATE payroll SET status='FINAL',finalized_at=?,finalized_by=? WHERE payroll_id='p'",
                   (NOW,self.owner.admin_id))
        # Same totals; only hours shifted.
        changed=replace(TERM,**parse_fixed_schedule(MASK,"11:00","18:00","14:00","15:00"))
        with self.assertRaises(EmploymentTermStateError):
            self.service.update(original.term_id,changed,expected=original)
        self.assertEqual(self.service.get(original.term_id),original)

    def test_employee_rfid_and_backup_compatibility(self):
        self.service.register(self.employee.employee_id,TERM)
        self.assign(self.employee.employee_id,self.owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        result=create_snapshot(self.db,self.folder/"backups")
        self.assertEqual(verify_snapshot(result.snapshot.folder).schema_version,6)
        self.integrity()


@unittest.skipIf(tk is None,"Tkinter unavailable")
class TclFormTests(unittest.TestCase):
    def test_live_derived_values_mode_switch_and_invalid_input(self):
        interp=tk.Tcl()
        form=make_form(interp,None,term_snapshot(TERM))
        form.supports_schedule_details=True
        form._legacy_fixed=False
        form.weekday_vars=[tk.BooleanVar(interp,value=bool(MASK & (1<<i))) for i in range(7)]
        for key in SCHEDULE_DETAIL_FIELDS[1:]:
            form.condition_values[key]=tk.StringVar(interp,value=CLOCK_VALUES[key])
        form._legacy_details=tk.BooleanVar(interp,value=True)
        form.weekday_boxes=[Mock() for _ in range(7)]
        form.calculated={k:Mock() for k in ("daily_scheduled_seconds","daily_break_seconds","daily_net_seconds","weekly_contract_seconds")}
        for key in ("schedule_hint","legacy_box","fixed_panel","summary_panel","day_summary",
                    "clock_summary","schedule_error","summary_title","summary_hint","reference_panel"):
            setattr(form,key,Mock())
        form.fields={k:Mock() for k in ("daily_scheduled_seconds","daily_break_seconds","weekly_contract_seconds")}
        form._sync_schedule_conditions()
        form.calculated["weekly_contract_seconds"].configure.assert_called_with(text="18시간 0분")
        form.weekday_vars[1].set(True)
        form._sync_schedule_conditions()
        form.calculated["weekly_contract_seconds"].configure.assert_called_with(text="24시간 0분")
        form.condition_values["work_end_minute"].set("99:00")
        form._sync_schedule_conditions()
        form.calculated["weekly_contract_seconds"].configure.assert_called_with(text="—")
        form.values["effective_from"].set("2027-02-01")
        with self.assertRaises(EmploymentTermValidationError):
            form.data()
        form.condition_values["work_end_minute"].set("17:00")
        self.assertEqual(form.data().weekly_contract_days,4)
        form.condition_values["schedule_type"].set("변동근무")
        form._sync_schedule_conditions()
        self.assertIsNone(form.data().work_weekday_mask)
        form.condition_values["schedule_type"].set("고정근무")
        form._sync_schedule_conditions()
        self.assertEqual(form.data().weekly_contract_days,4)

    def test_legacy_form_preserves_unknown_clock_values(self):
        interp=tk.Tcl()
        form=make_form(interp,None,term_snapshot(FIXED))
        form.supports_schedule_details=True
        form._legacy_fixed=True
        form._legacy_details=tk.BooleanVar(interp,value=False)
        form.weekday_vars=[tk.BooleanVar(interp,value=False) for _ in range(7)]
        for key in SCHEDULE_DETAIL_FIELDS[1:]:
            form.condition_values[key]=tk.StringVar(interp,value="")
        form.values["hourly_wage_krw"].set("13000")
        form.values["effective_from"].set("2027-02-01")
        self.assertEqual(form.data(),replace(FIXED,hourly_wage_krw=13000,effective_from="2027-02-01"))
        form._legacy_details.set(True)
        with self.assertRaises(EmploymentTermValidationError):
            form.data()


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealGuiTests(Fixture):
    VERSION=6
    def test_fixed_gui_save_reopen_and_change(self):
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
        form.condition_values["schedule_type"].set("고정근무")
        for i in (0,3,4):
            form.weekday_boxes[i].invoke()
        for key in SCHEDULE_DETAIL_FIELDS[1:]:
            form.condition_values[key].set(CLOCK_VALUES[key])
        form.condition_values["normal_worker_days_per_week"].set("5")
        root.update()
        self.assertEqual(form.calculated["weekly_contract_seconds"].cget("text"),"18시간 0분")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
            root.update()
            self.assertTrue(panel.open_change())
            self.assertEqual(panel.form._weekday_mask(),MASK)
            panel.form.values["effective_from"].set("2027-02-01")
            panel.form.weekday_boxes[1].invoke()
            self.assertTrue(panel.save())
        self.assertEqual(self.query("SELECT work_weekday_mask,weekly_contract_seconds FROM employment_terms ORDER BY effective_from"),
                         [(MASK,64800),(MASK|2,86400)])
        self.assertFalse(errors)
