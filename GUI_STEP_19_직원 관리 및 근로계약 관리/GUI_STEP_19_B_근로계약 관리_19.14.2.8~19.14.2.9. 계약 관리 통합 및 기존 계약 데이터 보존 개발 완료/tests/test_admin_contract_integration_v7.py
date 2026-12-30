"""STEP 19.14.2.8/9: all contract routes and lossless v5 -> v7 compatibility."""
from contextlib import closing
from dataclasses import replace
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.database.contract_schedule_migration import migrate as migrate_v6
from app.database.variable_schedule_migration import migrate as migrate_v7
from app.gui.employment_term_policy import (PRESERVE_UNCONFIRMED, REVISION_OPTIONS,
    initial_condition_values, initial_period_draft, existing_weekly_summary, schedule_options,
    prepare_term)
from app.gui.variable_schedule_draft import VariableDraft
from app.models.employment_term import EmploymentTermValidationError, EmploymentTermUnavailable
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.services.variable_schedule_policy import parse_shift
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from test_admin_employee_management import Fixture, NOW
from test_admin_employment_conditions import FIXED
from test_admin_employment_terms import PROFILE, TERM
from test_admin_employment_term_gui import term_snapshot
from test_admin_login import PASSWORD, tk

LEGACY = (
    FIXED,
    replace(FIXED, daily_scheduled_seconds=None, daily_break_seconds=None, weekly_contract_seconds=63001),
    replace(FIXED, schedule_type="VARIABLE", daily_scheduled_seconds=19801, weekly_contract_seconds=54003),
    replace(FIXED, schedule_type="VARIABLE", daily_scheduled_seconds=None, daily_break_seconds=None,
            weekly_contract_seconds=None, weekly_contract_days=None),
    TERM,  # v4-origin, unconfirmed weekly numbers
    replace(TERM, schedule_type="VARIABLE", weekly_contract_seconds=0, weekly_contract_days=None),
)


def form_for(interp, employee, original, mode, *, variable=True):
    """Actual form data/period methods, Tcl variables, calendar draft, widget doubles."""
    from app.gui.pages.employment_terms import EmploymentTermForm
    form = object.__new__(EmploymentTermForm)
    form.employee, form.original, form.mode = employee, original, mode
    form.supports_conditions=True
    form.supports_schedule_details=True
    form.supports_variable_schedule=variable
    form._combined=mode in REVISION_OPTIONS
    form.saving=False
    form._period_drafts={}
    draft=initial_period_draft(mode, original=original, default_start="2027-01-01")
    form.values={k:tk.StringVar(interp,value=v) for k,v in dict(
        hourly_wage_krw=str(original.hourly_wage_krw) if original else "12000",
        effective_from=draft.start,effective_to=draft.last_day).items()}
    form.indefinite=tk.BooleanVar(interp,value=draft.indefinite)
    form.condition_values={k:tk.StringVar(interp,value=v) for k,v in initial_condition_values(original,details=True).items()}
    form.uniform=tk.BooleanVar(interp,value=bool(original and original.daily_scheduled_seconds is not None))
    mask=original.work_weekday_mask if original else None
    form._legacy_fixed=bool(original and original.schedule_type=="FIXED" and mask is None)
    form._legacy_details=tk.BooleanVar(interp,value=not form._legacy_fixed)
    form.weekday_vars=[tk.BooleanVar(interp,value=bool((mask or 0)&(1<<i))) for i in range(7)]
    form.variable_summary_enabled=tk.BooleanVar(interp,value=existing_weekly_summary(original))
    form.draft=VariableDraft(original.variable_shifts if original else ())
    form.variable_calendar=Mock()
    form.variable_calendar.collect.side_effect=lambda:form.draft.collect(form._variable_period(),form.mode)
    form.variable_summary_box=Mock()
    form.revision_choice=tk.StringVar(interp,value=REVISION_OPTIONS[mode]) if form._combined else None
    form.revision_box=Mock() if form._combined else None
    form.start_picker,form.end_picker=Mock(),Mock()
    form.pickers=[form.start_picker,form.end_picker]
    form.start_label,form.indefinite_box,form.note=Mock(),Mock(),Mock()
    form.save_button,form.set_error=Mock(),Mock()
    form.weekday_boxes=[Mock() for _ in range(7)]
    form.fields={k:Mock() for k in form.condition_values}
    form.calculated={k:Mock() for k in ("daily_scheduled_seconds","daily_break_seconds","daily_net_seconds","weekly_contract_seconds")}
    for key in ("reference_panel","fixed_panel","summary_panel","legacy_box","schedule_hint",
                "day_summary","clock_summary","schedule_error","summary_title","summary_hint"):
        setattr(form,key,Mock())
    form.sync_end_state()
    return form


def panel_for(service,access,employee,form):
    from app.gui.pages.employment_terms import EmploymentTermsPanel
    panel=object.__new__(EmploymentTermsPanel)
    panel._closed=False
    panel.theme=Mock()
    panel.employee_id=employee.employee_id
    panel.form=form
    panel.authorize=Mock(side_effect=access.require_session)
    panel.operation=Mock(side_effect=lambda method,*args,**kw:getattr(service,method)(*args,**kw))
    panel._close_form=Mock(side_effect=lambda:setattr(panel,"form",None))
    panel.refresh=Mock(return_value=True)
    panel._message=Mock()
    panel._auth_failed=Mock()
    return panel


def save(service,access,employee,form,method,accept=True):
    panel=panel_for(service,access,employee,form)
    with patch("app.gui.pages.employment_terms.confirm_save",return_value=accept) as confirm:
        ok=panel.save()
        if not accept:
            assert not ok
            panel.operation.assert_not_called()
            return None,confirm
        if not ok:
            raise AssertionError(f"save failed: {form.set_error.call_args_list}")
        assert panel.operation.call_args.args[0]==method
        result=service.get(panel.refresh.call_args.kwargs["selected"])
        return result,confirm


class LegacyMigrationTests(Fixture):
    VERSION=5

    def test_v5_v6_v7_all_contract_shapes_and_existing_rfid_history(self):
        owner,access=self.setup_admin()
        employees=EmployeeService(access)
        service=EmploymentTermService(access)
        terms=[]
        for i,data in enumerate(LEGACY):
            employee=employees.register(replace(PROFILE,employee_code=f"LEG{i}"))
            terms.append(service.register(employee.employee_id,data))
        self.assign(terms[0].employee_id,owner.admin_id)
        self.assertEqual(self.tag(NOW,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(NOW+600,700,"CHECK_OUT").outcome,"CHECK_OUT")
        tables=[r[0] for r in self.query("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        cols={t:','.join('"'+r[1]+'"' for r in self.query(f'PRAGMA table_info("{t}")')) for t in tables}
        before={t:self.query(f'SELECT {cols[t]} FROM "{t}" ORDER BY rowid') for t in tables}
        v6=migrate_v6(self.db)
        v7=migrate_v7(self.db)
        for table, rows in before.items():
            sql=f'SELECT {cols[table]} FROM "{table}" ORDER BY rowid'
            for db in (self.db,v6.backup,v7.backup):
                self.assertEqual(self.query(sql,db=db),rows,table)
        self.assertEqual(self.query("PRAGMA user_version"),[(7,)])
        self.assertEqual(self.query("PRAGMA user_version",db=v6.backup),[(5,)])
        self.assertEqual(self.query("PRAGMA user_version",db=v7.backup),[(6,)])
        self.assertEqual(self.query("SELECT count(*) FROM employment_variable_shifts"),[(0,)])
        for term in terms:
            self.assertEqual(service.get(term.term_id),term)
            self.assertFalse(term.has_schedule_details)
        self.assertEqual(self.query("SELECT work_weekday_mask,work_start_minute,work_end_minute,break_start_minute,break_end_minute FROM employment_terms"),
                         [(None,)*5]*len(LEGACY))
        self.assertFalse(migrate_v7(self.db).migrated)
        self.integrity()


@unittest.skipIf(tk is None,"Tkinter unavailable")
class ContractRouteTests(Fixture):
    VERSION=7
    def setUp(self):
        super().setUp()
        _,self.access=self.setup_admin()
        self.employee=EmployeeService(self.access).register(PROFILE)
        self.service=EmploymentTermService(self.access)
        self.interp=tk.Tcl()

    def form(self,mode,original=None):
        return form_for(self.interp,self.employee,original,mode)

    def save(self,form,method,accept=True):
        return save(self.service,self.access,self.employee,form,method,accept)

    def test_fixed_all_four_routes(self):
        f=self.form("new")
        f.values["effective_to"].set("2027-03-31")
        f.condition_values["schedule_type"].set("고정근무")
        for i in (0,1,2): f.weekday_vars[i].set(True)
        for key,value in (("work_start_minute","10:00"),("work_end_minute","17:00"),
                          ("break_start_minute","13:00"),("break_end_minute","13:30")):
            f.condition_values[key].set(value)
        f.condition_values["normal_worker_days_per_week"].set("5")
        first,_=self.save(f,"register")
        self.assertEqual((first.weekly_contract_seconds,first.work_weekday_mask),(70200,7))
        f=self.form("correct",first)
        f.values["hourly_wage_krw"].set("12500")
        corrected,_=self.save(f,"update")
        self.assertEqual(corrected.as_input(),replace(first.as_input(),hourly_wage_krw=12500))
        f=self.form("change",corrected)
        f.values["effective_from"].set("2027-02-01")
        f.weekday_vars[2].set(False)
        f.weekday_vars[3].set(True)
        self.save(f,"change",accept=False)
        self.assertEqual(self.service.get(first.term_id),corrected)
        second,_=self.save(f,"change")
        self.assertEqual(second.work_weekday_mask,11)
        old=self.service.get(first.term_id)
        self.assertEqual(old.as_input(),replace(corrected.as_input(),effective_to="2027-02-01"))
        f=self.form("change",second)
        self.assertTrue(f.select_revision_mode("renew"))
        f.values["effective_to"].set("2027-06-30")
        third,_=self.save(f,"renew")
        self.assertEqual(third.as_input(),replace(second.as_input(),effective_from="2027-04-01",effective_to="2027-07-01"))
        self.assertEqual(self.service.get(second.term_id),second)
        self.integrity()

    def test_variable_all_four_routes_and_explicit_weekly_summary(self):
        f=self.form("new")
        f.values["effective_to"].set("2027-03-31")
        f.condition_values["schedule_type"].set("변동근무")
        f.draft.set("2027-01-07",("18:00","23:00","20:00","20:30"))
        f.draft.set("2027-02-01",("22:00","06:00","01:00","01:30"))
        first,_=self.save(f,"register")
        self.assertEqual(len(first.variable_shifts),2)
        self.assertIsNone(first.weekly_contract_seconds)
        f=self.form("correct",first)
        f.draft.set("2027-01-07",("18:00","23:30","20:00","20:30"))
        corrected,_=self.save(f,"update")
        self.assertEqual(corrected.variable_shifts[0].net_seconds,18000)
        f=self.form("change",corrected)
        f.values["effective_from"].set("2027-02-01")
        f.values["hourly_wage_krw"].set("13000")
        second,_=self.save(f,"change")
        self.assertEqual(self.service.get(first.term_id).variable_shifts,(corrected.variable_shifts[0],))
        self.assertEqual(second.variable_shifts,(corrected.variable_shifts[1],))
        f=self.form("change",second)
        self.assertTrue(f.select_revision_mode("renew"))
        f.values["effective_to"].set("2027-06-30")
        f.draft.set("2027-04-04",("09:00","16:00","",""))
        third,_=self.save(f,"renew")
        self.assertEqual([shift.work_date for shift in third.variable_shifts],["2027-04-04"])
        self.assertEqual(self.service.get(second.term_id),second)
        self.assertIsNone(third.weekly_contract_seconds)
        self.integrity()

    def test_switch_fixed_to_variable_retains_saved_weekly_conditions_by_default(self):
        first=self.service.register(self.employee.employee_id,FIXED)
        f=self.form("change",first)
        self.assertTrue(f.variable_summary_enabled.get())
        f.values["effective_from"].set("2027-02-01")
        f.condition_values["schedule_type"].set("변동근무")
        data=f.data()
        self.assertEqual(data,replace(FIXED,schedule_type="VARIABLE",effective_from="2027-02-01"))
        f.variable_summary_enabled.set(False)
        f.values["hourly_wage_krw"].set("13000")
        _,confirm=self.save(f,"change")
        self.assertIn("미지정으로 변경",confirm.call_args.args[2])

    def test_unconfirmed_cannot_be_applied_to_new_or_confirmed_contract(self):
        self.assertNotIn(PRESERVE_UNCONFIRMED,schedule_options(None))
        self.assertNotIn(PRESERVE_UNCONFIRMED,schedule_options(term_snapshot(FIXED)))
        for mode,original in (("new",None),("correct",term_snapshot(FIXED))):
            with self.assertRaises(EmploymentTermValidationError):
                prepare_term(mode,original=original,wage="13000",start="2027-01-01",
                             last_day="2027-03-31",indefinite=False,
                             conditions={"schedule_type":PRESERVE_UNCONFIRMED})

    def test_variable_successor_audit_failure_rolls_back_dates(self):
        data=replace(FIXED,schedule_type="VARIABLE",variable_shifts=(
            parse_shift("2027-01-07","18:00","23:00"),parse_shift("2027-02-01","22:00","06:00")))
        first=self.service.register(self.employee.employee_id,data)
        f=self.form("change",first)
        f.values["effective_from"].set("2027-02-01")
        f.values["hourly_wage_krw"].set("13000")
        panel=panel_for(self.service,self.access,self.employee,f)
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True), \
             patch("app.repositories.audit_repository.AuditRepository.append",side_effect=sqlite3.OperationalError):
            self.assertFalse(panel.save())
        self.assertEqual(self.service.get(first.term_id),first)
        self.assertEqual(self.service.history(self.employee.employee_id).items,(first,))
        self.integrity()


@unittest.skipIf(tk is None,"Tkinter unavailable")
class MigratedContractEditTests(Fixture):
    VERSION=5

    def test_all_legacy_variants_survive_correction_change_and_renewal(self):
        _,access=self.setup_admin()
        employees=EmployeeService(access)
        service=EmploymentTermService(access)
        pairs=[]
        for i,data in enumerate(LEGACY):
            employee=employees.register(replace(PROFILE,employee_code=f"LEG{i}"))
            pairs.append((employee,service.register(employee.employee_id,data)))
        migrate_v6(self.db)
        migrate_v7(self.db)
        interp=tk.Tcl()
        for employee,first in pairs:
            with self.subTest(original=first.as_input()):
                f=form_for(interp,employee,first,"correct")
                if not first.conditions_confirmed:
                    self.assertEqual(f.condition_values["schedule_type"].get(),PRESERVE_UNCONFIRMED)
                    f._sync_schedule_conditions()
                    f.reference_panel.grid_remove.assert_called()
                    f.summary_panel.grid_remove.assert_called()
                    self.assertIn("미확정",f.schedule_hint.configure.call_args.kwargs["text"])
                f.values["hourly_wage_krw"].set("12500")
                corrected,_=save(service,access,employee,f,"update")
                self.assertEqual(corrected.as_input(),replace(first.as_input(),hourly_wage_krw=12500))
                f=form_for(interp,employee,corrected,"change")
                f.values["effective_from"].set("2027-02-01")
                f.values["hourly_wage_krw"].set("13000")
                second,_=save(service,access,employee,f,"change")
                self.assertEqual(second.as_input(),replace(corrected.as_input(),effective_from="2027-02-01",hourly_wage_krw=13000))
                self.assertEqual(service.get(first.term_id).as_input(),replace(corrected.as_input(),effective_to="2027-02-01"))
                f=form_for(interp,employee,second,"renew")
                f.values["effective_to"].set("2027-06-30")
                third,_=save(service,access,employee,f,"renew")
                self.assertEqual(third.as_input(),replace(second.as_input(),effective_from="2027-04-01",effective_to="2027-07-01"))
                self.assertEqual(service.get(second.term_id),second)
        self.assertEqual(self.query("SELECT count(*) FROM employment_variable_shifts"),[(0,)])
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms WHERE work_weekday_mask IS NOT NULL"),[(0,)])
        audit=AdminAuditQueryService(access).load(AuditQuery(category="employment_terms"))
        self.assertTrue(any("근로계약 갱신" in r.detail for r in audit.rows))
        self.integrity()

    def test_actual_tk_migrated_unconfirmed_editor_preserves_on_save(self):
        try:
            root=tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        errors=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        self.addCleanup(lambda:self.assertFalse(errors))
        _,access=self.setup_admin()
        employee=EmployeeService(access).register(PROFILE)
        service=EmploymentTermService(access)
        original=service.register(employee.employee_id,TERM)
        access.auth.logout()
        migrate_v6(self.db)
        migrate_v7(self.db)
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        auth=access.auth
        controller=AuthController(root,auth,initial="employees",context=AdminContext(AdminSettings(self.db,"BR"),auth))
        self.addCleanup(controller.close)
        self.assertIsNone(controller.submit_login("owner",PASSWORD))
        root.update()
        page=controller.app.pages["employees"]
        page.table.tree.selection_set(employee.employee_id)
        self.assertTrue(page.open_terms())
        panel=page.terms_view
        panel.table.tree.selection_set(original.term_id)
        self.assertTrue(panel.open_correct())
        root.update()
        form=panel.form
        self.assertEqual(form.condition_values["schedule_type"].get(),PRESERVE_UNCONFIRMED)
        self.assertFalse(form.fixed_panel.winfo_ismapped())
        form.values["hourly_wage_krw"].set("13000")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
        self.assertEqual(self.query("SELECT weekly_contract_seconds,weekly_contract_days,conditions_confirmed,hourly_wage_krw FROM employment_terms"),
                         [(54000,3,0,13000)])
        self.assertFalse(errors)
