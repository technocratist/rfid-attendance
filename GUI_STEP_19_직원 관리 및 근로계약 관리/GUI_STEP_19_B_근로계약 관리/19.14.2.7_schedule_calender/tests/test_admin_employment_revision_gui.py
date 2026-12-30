"""STEP 19.14.1: one change/renewal editor, separate correction and history.

Headless tests exercise the actual form and save callbacks with Tcl variables
and widget doubles; a real Tk screen acceptance test is also included.
"""
from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from app.gui.employment_term_policy import (
    REVISION_OPTIONS, PeriodDraft, initial_period_draft,
)
from app.models.employment_term import EmploymentTermValidationError
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from test_admin_employee_management import Fixture
from test_admin_employment_conditions import FIXED, VALUES
from test_admin_employment_term_gui import term_snapshot
from test_admin_employment_terms import PROFILE
from test_admin_login import PASSWORD, tk


class PeriodDraftTests(unittest.TestCase):
    def test_distinct_date_defaults_for_change_and_renew(self):
        term = term_snapshot(FIXED)
        self.assertEqual(initial_period_draft("change", original=term),
                         PeriodDraft("", "2027-03-31", False))
        self.assertEqual(initial_period_draft("renew", original=term),
                         PeriodDraft("2027-04-01", "", False))
        self.assertEqual(initial_period_draft("correct", original=term),
                         PeriodDraft("2027-01-01", "2027-03-31", False))
        self.assertEqual(initial_period_draft("new", default_start="2027-08-01"),
                         PeriodDraft("2027-08-01", "", False))

    def test_indefinite_and_invalid_mode(self):
        term = term_snapshot(replace(FIXED, effective_to=None))
        self.assertEqual(initial_period_draft("change", original=term), PeriodDraft("", "", True))
        self.assertEqual(initial_period_draft("renew", original=term), PeriodDraft("", "", True))
        for mode, original in (("wrong", term), ("renew", None), ("new", term)):
            with self.subTest(mode=mode), self.assertRaises(EmploymentTermValidationError):
                initial_period_draft(mode, original=original)


def make_form(interp, employee, original, mode="change", *, supports_conditions=True):
    """Set up real form methods without constructing Tk widgets."""
    from app.gui.pages.employment_terms import EmploymentTermForm
    form = object.__new__(EmploymentTermForm)
    form.mode, form.original, form.employee = mode, original, employee
    form.supports_conditions = supports_conditions
    form.supports_schedule_details = False
    form.supports_variable_schedule = False
    form._combined = supports_conditions and mode in REVISION_OPTIONS
    form.saving = False
    form._period_drafts = {}
    draft = initial_period_draft(mode, original=original)
    form.values = {
        "hourly_wage_krw": tk.StringVar(interp, value=str(original.hourly_wage_krw)),
        "effective_from": tk.StringVar(interp, value=draft.start),
        "effective_to": tk.StringVar(interp, value=draft.last_day),
    }
    form.indefinite = tk.BooleanVar(interp, value=draft.indefinite)
    base = VALUES | {"weekly_contract_seconds": "15:00",
                     "schedule_type": "고정근무" if original.schedule_type == "FIXED" else "변동근무"}
    form.condition_values = {k:tk.StringVar(interp, value=v) for k,v in base.items() if k != "uniform"}
    form.uniform = tk.BooleanVar(interp, value=base["uniform"])
    form.revision_choice = (tk.StringVar(interp, value=REVISION_OPTIONS[mode])
                            if form._combined else None)
    form.revision_box = Mock() if form._combined else None
    form.start_picker, form.end_picker = Mock(), Mock()
    form.pickers = [form.start_picker, form.end_picker]
    form.start_label, form.indefinite_box, form.note = Mock(), Mock(), Mock()
    form.save_button, form.set_error = Mock(), Mock()
    form.sync_end_state()
    return form


@unittest.skipIf(tk is None, "Tkinter unavailable")
class RevisionFormTests(unittest.TestCase):
    def setUp(self):
        self.interp = tk.Tcl()
        self.term = term_snapshot(FIXED)
        self.form = make_form(self.interp, None, self.term)

    def test_switch_preserves_shared_fields_and_independent_dates(self):
        form = self.form
        form.values["hourly_wage_krw"].set("13000")
        form.condition_values["schedule_type"].set("변동근무")
        form.values["effective_from"].set("2027-02-01")
        self.assertTrue(form.select_revision_mode("renew"))
        self.assertEqual(form.values["effective_from"].get(), "2027-04-01")
        self.assertEqual(form.values["effective_to"].get(), "")
        form.indefinite_box.state.assert_called_with(["!disabled"])
        form.end_picker.field.state.assert_called_with(["!disabled"])
        self.assertTrue(form.calendar_allowed(form.end_picker))
        form.start_picker.close.assert_called()
        form.end_picker.close.assert_called()
        form.values["effective_from"].set("2027-05-01")
        form.values["effective_to"].set("2027-07-31")
        self.assertTrue(form.select_revision_mode("change"))
        self.assertEqual(form.values["effective_from"].get(), "2027-02-01")
        self.assertEqual(form.values["effective_to"].get(), "2027-03-31")
        form.indefinite_box.state.assert_called_with(["disabled"])
        self.assertFalse(form.calendar_allowed(form.end_picker))
        self.assertEqual(form.data().effective_to, self.term.effective_to)
        self.assertTrue(form.select_revision_mode("renew"))
        self.assertEqual(form.values["effective_to"].get(), "2027-07-31")
        self.assertEqual(form.values["effective_from"].get(), "2027-05-01")
        result = form.data()
        self.assertEqual((result.hourly_wage_krw, result.schedule_type, result.effective_to),
                         (13000,"VARIABLE","2027-08-01"))

    def test_indefinite_isolation_and_fixed_end(self):
        form = self.form
        form.select_revision_mode("renew")
        form.indefinite.set(True)
        form.sync_end_state()
        self.assertFalse(form.calendar_allowed(form.end_picker))
        form.select_revision_mode("change")
        self.assertFalse(form.indefinite.get())
        self.assertEqual(form.values["effective_to"].get(), "2027-03-31")
        form.select_revision_mode("renew")
        self.assertTrue(form.indefinite.get())
        self.assertEqual(form.values["effective_to"].get(), "")
        self.assertIsNone(form.data().effective_to)

    def test_open_ended_change_locks_end_and_renew_can_be_finite(self):
        form = make_form(self.interp, None, replace(self.term,effective_to=None))
        form.values["effective_from"].set("2027-02-01")
        form.values["hourly_wage_krw"].set("13500")
        self.assertFalse(form.calendar_allowed(form.end_picker))
        self.assertIsNone(form.data().effective_to)
        form.select_revision_mode("renew")
        self.assertEqual(form.values["effective_from"].get(), "")
        form.indefinite.set(False)
        form.sync_end_state()
        form.values["effective_from"].set("2027-03-01")
        form.values["effective_to"].set("2027-08-31")
        self.assertEqual(form.data().effective_to, "2027-09-01")
        form.select_revision_mode("change")
        self.assertTrue(form.indefinite.get())
        self.assertIsNone(form.data().effective_to)

    def test_guard_invalid_choice_and_choice_during_save(self):
        form = self.form
        form.set_saving(True)
        form.revision_box.state.assert_called_with(["disabled"])
        form.revision_choice.set(REVISION_OPTIONS["renew"])
        self.assertFalse(form._on_revision_selected())
        self.assertEqual(form.mode,"change")
        self.assertEqual(form.revision_choice.get(),REVISION_OPTIONS["change"])
        form.set_saving(False)
        form.revision_box.state.assert_called_with(["!disabled"])
        form.revision_choice.set("unexpected")
        self.assertFalse(form._on_revision_selected())
        self.assertEqual(form.revision_choice.get(),REVISION_OPTIONS["change"])
        form.revision_choice.set(REVISION_OPTIONS["renew"])
        with self.assertRaises(EmploymentTermValidationError):
            form.data()

    def test_correction_and_legacy_v4_cannot_change_operation(self):
        for mode,supports in (("correct",True),("change",False)):
            with self.subTest(mode=mode,supports=supports):
                form = make_form(self.interp,None,self.term,mode,supports_conditions=supports)
                self.assertIsNone(form.revision_choice)
                self.assertFalse(form.select_revision_mode("renew"))
                self.assertEqual(form.mode,mode)

    def test_no_selected_mode_without_contract(self):
        from app.gui.pages.employment_terms import EmploymentTermsPanel
        panel=object.__new__(EmploymentTermsPanel)
        panel._selected=Mock(return_value=None)
        panel._closed=False
        panel._overview=Mock()
        panel.form=None
        panel.authorize=Mock()
        self.assertFalse(panel.open_change_or_renew())
        panel.authorize.assert_not_called()


@unittest.skipIf(tk is None, "Tkinter unavailable")
class RevisionSaveIntegrationTests(Fixture):
    VERSION = 5

    def setUp(self):
        super().setUp()
        self.interp=tk.Tcl()
        _,self.access=self.setup_admin()
        self.employee=EmployeeService(self.access).register(PROFILE)
        self.service=EmploymentTermService(self.access)
        self.original=self.service.register(self.employee.employee_id,FIXED)

    def panel(self, original, mode="change"):
        from app.gui.pages.employment_terms import EmploymentTermsPanel
        panel=object.__new__(EmploymentTermsPanel)
        panel._closed=False
        panel.theme=Mock()
        panel.employee_id=self.employee.employee_id
        panel.form=make_form(self.interp,self.employee,original,mode)
        panel.authorize=Mock(side_effect=self.access.require_session)
        panel.operation=Mock(side_effect=lambda method,*args,**kw:getattr(self.service,method)(*args,**kw))
        panel._close_form=Mock(side_effect=lambda:setattr(panel,"form",None))
        panel.refresh=Mock(return_value=True)
        panel._message=Mock()
        panel._auth_failed=Mock()
        return panel

    def test_selected_operation_dispatch_and_historical_audit(self):
        panel=self.panel(self.original)
        form=panel.form
        form.values["hourly_wage_krw"].set("13000")
        form.values["effective_from"].set("2027-02-01")
        # Switching and canceling confirmation must not modify the DB.
        form.select_revision_mode("renew")
        form.select_revision_mode("change")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=False):
            self.assertFalse(panel.save())
        panel.operation.assert_not_called()
        self.assertEqual(self.service.history(self.employee.employee_id).items,(self.original,))
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True) as confirm:
            self.assertTrue(panel.save())
            self.assertIn("조건 변경",confirm.call_args.args[2])
        method, original_id, dto=panel.operation.call_args.args
        self.assertEqual((method, original_id, dto.effective_from, dto.effective_to),
                         ("change",self.original.term_id,"2027-02-01","2027-04-01"))
        self.assertEqual(panel.operation.call_args.kwargs["expected"],self.original)
        self.assertEqual(self.service.get(self.original.term_id).effective_to,"2027-02-01")
        second=self.service.applicable(self.employee.employee_id,"2027-02-01")
        self.assertEqual(second.hourly_wage_krw,13000)

        panel=self.panel(second)
        form=panel.form
        form.revision_choice.set(REVISION_OPTIONS["renew"])
        self.assertTrue(form._on_revision_selected())
        form.values["effective_to"].set("2027-06-30")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True) as confirm:
            self.assertTrue(panel.save())
            self.assertIn("갱신",confirm.call_args.args[2])
        self.assertEqual(panel.operation.call_args.args[0],"renew")
        third=self.service.applicable(self.employee.employee_id,"2027-04-01")
        self.assertEqual((third.hourly_wage_krw,third.effective_to),(13000,"2027-07-01"))

        panel=self.panel(third,"correct")
        panel.form.values["hourly_wage_krw"].set("14000")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
        self.assertEqual(panel.operation.call_args.args[0],"update")
        self.assertEqual(self.service.get(third.term_id).hourly_wage_krw,14000)
        self.assertEqual(len(self.service.history(self.employee.employee_id).items),3)
        self.assertEqual(self.query("PRAGMA user_version"),[(5,)])
        audit=AdminAuditQueryService(self.access).load(AuditQuery(category="employment_terms"))
        self.assertEqual(len(audit.rows),5)
        self.assertTrue(any("근로계약 갱신" in row.detail for row in audit.rows))
        self.assertTrue(any("근로계약 조건 변경" in row.detail for row in audit.rows))
        self.integrity()

    def test_validation_and_expiry_prevent_writes(self):
        panel=self.panel(self.original)
        form=panel.form
        form.values["hourly_wage_krw"].set("13000")
        form.values["effective_from"].set("2027-04-01")  # not inside original interval
        with patch("app.gui.pages.employment_terms.confirm_save") as confirm:
            self.assertFalse(panel.save())
            confirm.assert_not_called()
        panel.operation.assert_not_called()
        form.select_revision_mode("renew")
        form.values["effective_to"].set("2027-06-30")
        def expire(*_):
            self.access.auth.logout()
            self.assertFalse(form.select_revision_mode("change"))
            return True
        with patch("app.gui.pages.employment_terms.confirm_save",side_effect=expire):
            self.assertFalse(panel.save())
        panel.operation.assert_not_called()
        panel._auth_failed.assert_called_once()
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(1,)])


@unittest.skipIf(tk is None, "Tkinter unavailable")
class RealRevisionGuiTests(Fixture):
    VERSION=5

    def test_single_button_and_same_form_with_mode_switch(self):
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
        original=service.register(employee.employee_id,FIXED)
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
        self.assertEqual(panel.change_button.cget("text"),"계약 변경·갱신")
        self.assertFalse(hasattr(panel,"renew_button"))
        panel.table.tree.selection_set(original.term_id)
        root.update()
        panel.change_button.invoke()
        root.update()
        form=panel.form
        self.assertIsNotNone(form)
        self.assertTrue(form.end_picker.field.instate(["disabled"]))
        form.values["hourly_wage_krw"].set("13000")
        form.values["effective_from"].set("2027-02-01")
        form.revision_box.current(1)
        form.revision_box.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertIs(panel.form,form)
        self.assertFalse(form.end_picker.field.instate(["disabled"]))
        self.assertEqual(form.values["effective_from"].get(),"2027-04-01")
        self.assertEqual(form.values["hourly_wage_krw"].get(),"13000")
        form.values["effective_to"].set("2027-06-30")
        form.revision_box.current(0)
        form.revision_box.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertTrue(form.end_picker.field.instate(["disabled"]))
        self.assertEqual(form.values["effective_from"].get(),"2027-02-01")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
        root.update()
        panel.change_button.invoke()
        root.update()
        form=panel.form
        form.revision_box.current(1)
        form.revision_box.event_generate("<<ComboboxSelected>>")
        root.update()
        form.values["effective_to"].set("2027-06-30")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(panel.save())
        root.update()
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(3,)])
        panel.correct_button.invoke()
        root.update()
        self.assertIsNone(panel.form.revision_box)
        self.assertTrue(panel.cancel())
        self.assertFalse(errors)
