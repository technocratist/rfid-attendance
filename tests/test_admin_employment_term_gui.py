"""STEP 19.10/11 contract form conversions, overview and GUI acceptance."""
from dataclasses import replace
from datetime import date
import unittest
from unittest.mock import Mock, patch

from app.gui.employment_term_policy import (
    exclusive_end, inclusive_end, parse_wage, prepare_term, period_status, end_label,
)
from app.models.auth import SessionRequired
from app.models.employment_term import EmploymentTerm, EmploymentTermConflict, EmploymentTermValidationError, EmploymentTermNotFound
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from test_admin_employee_management import Fixture, DATA
from test_admin_employment_terms import TERM
from test_admin_login import PASSWORD, NEW_PASSWORD, tk

PROFILE = replace(DATA, workplace_code="SS_GN1")
AS_OF = date(2027, 1, 15)


def term_snapshot(data=TERM):
    return EmploymentTerm("term","emp",**data.__dict__,created_at=1)


class FormPolicyTests(unittest.TestCase):
    def test_inclusive_end_roundtrip_leap_and_single_day(self):
        for inclusive,exclusive in (
            ("2027-03-31","2027-04-01"),("2028-02-29","2028-03-01"),
            ("2027-12-31","2028-01-01"),("9998-12-30","9998-12-31"),
        ):
            self.assertEqual(exclusive_end(inclusive,False),exclusive)
            self.assertEqual(inclusive_end(exclusive),inclusive)
        d=prepare_term("new",wage="12000",start="2027-01-01",last_day="2027-01-01",indefinite=False)
        self.assertEqual(d.effective_to,"2027-01-02")

    def test_invalid_dates_and_wages(self):
        for wage in ("","0","-1","1.5","12,000","10원","１２３","1e5","9"*5000, str(2**63)):
            with self.subTest(wage=wage[:20]),self.assertRaises(EmploymentTermValidationError):
                parse_wage(wage)
        for end in ("","2027-02-29","2027-1-1","9998-12-31"):
            with self.subTest(end=end),self.assertRaises(EmploymentTermValidationError):
                exclusive_end(end,False)
        self.assertEqual(parse_wage("12000"),12000)
        with self.assertRaises(EmploymentTermValidationError):
            prepare_term("new",wage="12000",start="2027-02-01",last_day="2027-01-31",indefinite=False)

    def test_indefinite_requires_explicit_switch_and_provisional_fields(self):
        data=prepare_term("new",wage="12000",start="2027-01-01",last_day="",indefinite=True)
        self.assertIsNone(data.effective_to)
        self.assertEqual(data.schedule_type,"VARIABLE")
        self.assertIsNone(data.weekly_contract_seconds)
        self.assertIsNone(data.weekly_contract_days)
        self.assertEqual(inclusive_end(None),"")
        self.assertEqual(end_label(None),"종료일 없음")
        with self.assertRaises(EmploymentTermValidationError):
            prepare_term("new",wage="12000",start="2027-01-01",last_day="",indefinite=False)

    def test_correction_copies_existing_conditions(self):
        original=term_snapshot()
        result=prepare_term("correct",original=original,wage="13000",start="2027-01-01",
                            last_day="2027-04-30",indefinite=False)
        self.assertEqual(result,replace(TERM,hourly_wage_krw=13000,effective_to="2027-05-01"))
        result=prepare_term("correct",original=original,wage="12000",start="2027-01-01",
                            last_day="",indefinite=True)
        self.assertEqual(result,replace(TERM,effective_to=None))
        with self.assertRaises(EmploymentTermValidationError):
            prepare_term("correct",original=original,wage="12000",start="2027-01-01",
                         last_day="2027-03-31",indefinite=False)

    def test_wage_change_keeps_end_and_all_work_conditions(self):
        original=term_snapshot()
        result=prepare_term("change",original=original,wage="13500",start="2027-02-01",
                            last_day="2099-01-01",indefinite=True)
        self.assertEqual(result,replace(TERM,hourly_wage_krw=13500,effective_from="2027-02-01"))
        for start,amount in (("2027-01-01","13000"),("2027-04-01","13000"),("2027-02-01","12000")):
            with self.assertRaises(EmploymentTermValidationError):
                prepare_term("change",original=original,wage=amount,start=start,last_day="",indefinite=False)

    def test_calendar_period_status(self):
        from app.models.employee import Employee
        emp=Employee("emp","b","BR","E","Test",None,None,"2026-01-01",None,"ACTIVE",1,1,1)
        t=term_snapshot()
        for day,status in (("2026-12-31","future"),("2027-01-01","current"),
                           ("2027-03-31","current"),("2027-04-01","expired")):
            self.assertEqual(period_status(t,emp,day),status)
        self.assertEqual(period_status(t,emp,"2027-02-01",review_required=True),"review")
        resigned=replace(emp,resigned_on="2027-01-31",status="RESIGNED")
        self.assertEqual(period_status(t,resigned,"2027-02-01"),"resigned")
        self.assertEqual(period_status(replace(t,effective_to="bad"),emp,"2027-01-01"),"review")


class OverviewTests(Fixture):
    VERSION=4

    def setUp(self):
        super().setUp()
        _,self.access=self.setup_admin()
        self.employee=EmployeeService(self.access).register(PROFILE)
        self.service=EmploymentTermService(self.access)

    def test_overview_current_independent_of_history_page(self):
        e=self.employee.employee_id
        current=self.service.register(e,TERM)
        later=self.service.register(e,replace(TERM,effective_from="2027-04-01",effective_to=None))
        with patch("app.services.employment_term_service.today_kst",return_value=AS_OF):
            result=self.service.overview(e,limit=1)
            self.assertEqual((result.employee,result.as_of,result.current),(self.employee,"2027-01-15",current))
            self.assertEqual(result.history.items,(later,))
            self.assertEqual(result.history.total,2)
            self.assertFalse(result.current_review_required)
        self.assertEqual(self.query("PRAGMA user_version"),[(4,)])

    def test_overview_no_contract_or_outside_employment(self):
        e=self.employee.employee_id
        with patch("app.services.employment_term_service.today_kst",return_value=AS_OF):
            self.assertIsNone(self.service.overview(e).current)
            self.service.register(e,replace(TERM,effective_to=None))
            employee=EmployeeService(self.access).update(e,replace(self.employee.as_input(),status="RESIGNED",
                                                                      resigned_on="2027-01-10"),expected_revision=1)
            result=self.service.overview(e)
            self.assertEqual(result.employee,employee)
            self.assertIsNone(result.current)
            self.assertEqual(result.history.total,1)

    def test_overview_ambiguous_contract_shows_review_and_retains_history(self):
        e=self.employee.employee_id
        self.service.register(e,TERM)
        trigger=self.query("SELECT sql FROM sqlite_schema WHERE name='employment_terms_overlap_insert'")[0][0]
        self.write("DROP TRIGGER employment_terms_overlap_insert")
        self.write("""INSERT INTO employment_terms(term_id,employee_id,effective_from,effective_to,
                      hourly_wage_krw,schedule_type) VALUES('legacy',?,'2027-01-02',NULL,14000,'VARIABLE')""",(e,))
        self.write(trigger)
        with patch("app.services.employment_term_service.today_kst",return_value=AS_OF):
            result=self.service.overview(e)
        self.assertTrue(result.current_review_required)
        self.assertIsNone(result.current)
        self.assertEqual(result.history.total,2)

    def test_changed_hire_date_requires_review_instead_of_guessing_wage(self):
        e=self.employee.employee_id
        self.service.register(e,TERM)
        EmployeeService(self.access).update(e,replace(self.employee.as_input(),hired_on="2027-01-10"),
                                             expected_revision=1)
        with patch("app.services.employment_term_service.today_kst",return_value=AS_OF):
            view=self.service.overview(e)
        self.assertTrue(view.current_review_required)
        self.assertIsNone(view.current)
        self.assertEqual(view.history.total,1)

    def test_overview_scoped_and_revoked(self):
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.write("INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES('else','other','E','Test','2026-01-01')")
        with self.assertRaises(EmploymentTermNotFound):
            self.service.overview("else")
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):
            self.service.overview(self.employee.employee_id)


@unittest.skipIf(tk is None,"Tkinter unavailable")
class PanelCallbackTests(unittest.TestCase):
    """Run real save callback without a graphical display."""
    def setUp(self):
        from app.gui.pages.employment_terms import EmploymentTermsPanel
        from app.models.employee import Employee
        self.panel=object.__new__(EmploymentTermsPanel)
        self.panel._closed=False
        self.panel.theme=Mock()
        self.panel.employee_id="emp"
        self.panel.authorize=Mock()
        self.panel.operation=Mock(return_value=Mock(term_id="new-id"))
        self.panel.form=Mock()
        self.panel._close_form=Mock()
        self.panel.refresh=Mock(return_value=True)
        self.panel._message=Mock()
        self.panel._auth_failed=Mock()
        self.form=self.panel.form
        self.form.saving=False
        self.form.mode="new"
        self.form.original=None
        self.form.employee=Employee("emp","b","BR","E","Test",None,None,"2026-01-01",None,"ACTIVE",1,1,1)
        self.form.data.return_value=TERM

    def test_confirmation_required_and_single_submit(self):
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=False):
            self.assertFalse(self.panel.save())
        self.panel.operation.assert_not_called()
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(self.panel.save())
        self.panel.operation.assert_called_once_with("register","emp",TERM)
        self.panel.refresh.assert_called_once_with(selected="new-id")

    def test_invalid_input_no_confirmation(self):
        self.form.data.side_effect=EmploymentTermValidationError("hourly_wage_krw","bad")
        with patch("app.gui.pages.employment_terms.confirm_save") as confirm:
            self.assertFalse(self.panel.save())
        confirm.assert_not_called()
        self.panel.operation.assert_not_called()
        self.form.set_error.assert_called_with("bad","hourly_wage_krw")

    def test_navigation_during_confirmation_no_write(self):
        def navigate(*_):
            self.panel._closed=True
            self.panel.form=None
            return True
        with patch("app.gui.pages.employment_terms.confirm_save",side_effect=navigate):
            self.assertFalse(self.panel.save())
        self.panel.operation.assert_not_called()

    def test_auth_recheck_before_write(self):
        self.panel.authorize.side_effect=[None,SessionRequired("expired")]
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertFalse(self.panel.save())
        self.panel.operation.assert_not_called()
        self.panel._auth_failed.assert_called_once()

    def test_change_update_route_preserves_expected_and_handles_conflict(self):
        original=term_snapshot()
        self.form.original=original
        self.form.mode="change"
        changed=replace(TERM,effective_from="2027-02-01",hourly_wage_krw=13000)
        self.form.data.return_value=changed
        self.panel.operation.side_effect=EmploymentTermConflict()
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertFalse(self.panel.save())
        self.panel.operation.assert_called_once_with("change",original.term_id,changed,expected=original)
        self.assertIn("다시",self.form.set_error.call_args.args[0])
        self.panel.operation.reset_mock(side_effect=True)
        self.panel.operation.return_value=Mock(term_id="term")
        self.form.mode="correct"
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(self.panel.save())
        self.panel.operation.assert_called_once_with("update",original.term_id,changed,expected=original)


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealContractGuiTests(Fixture):
    VERSION=4

    def setUp(self):
        super().setUp()
        try:
            self.root=tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.callback_errors=[]
        self.root.report_callback_exception=lambda *args:self.callback_errors.append(args)
        self.addCleanup(self.close)
        _,access=self.setup_admin()
        self.employee=EmployeeService(access).register(PROFILE)
        access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        self.auth_obj=access.auth
        self.auth_obj.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        self.controller=AuthController(self.root,self.auth_obj,initial="employees",
                                       context=AdminContext(AdminSettings(self.db,"BR"),self.auth_obj))
        mock_today=patch("app.services.employment_term_service.today_kst",return_value=AS_OF)
        mock_today.start()
        self.addCleanup(mock_today.stop)

    def close(self):
        if hasattr(self,"controller"):
            self.controller.close()
        else:
            self.root.destroy()
        self.assertFalse(self.callback_errors)

    def open_contracts(self,username="owner",password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username,password))
        self.root.update()
        app=self.controller.app
        page=app.pages["employees"]
        page.table.tree.selection_set(self.employee.employee_id)
        self.root.update()
        self.assertFalse(page.terms_button.instate(["disabled"]))
        self.assertTrue(page.open_terms())
        self.root.update()
        return app,page,page.terms_view

    def fill_new(self,view,*,wage="12000",start="2027-01-01",end="2027-03-31",indefinite=False):
        self.assertTrue(view.open_new())
        f=view.form
        f.values["hourly_wage_krw"].set(wage)
        f.values["effective_from"].set(start)
        f.values["effective_to"].set(end)
        f.indefinite.set(indefinite)
        f.sync_end_state()
        return f

    def test_register_inclusive_dates_status_and_change(self):
        app,page,view=self.open_contracts()
        self.assertIn("없음",view.summary.cget("text"))
        form=self.fill_new(view)
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(view.save())
        self.assertEqual(self.query("SELECT effective_from,effective_to,hourly_wage_krw FROM employment_terms"),
                         [("2027-01-01","2027-04-01",12000)])
        self.assertIn("12,000원",view.summary.cget("text"))
        term_id,=view.table.tree.get_children()
        self.assertEqual(view.table.tree.item(term_id,"values")[1],"2027-03-31")
        view.table.tree.selection_set(term_id)
        self.assertTrue(view.open_change())
        form=view.form
        self.assertTrue(form.end_picker.field.instate(["disabled"]))
        self.assertIsNone(form.end_picker.open())
        form.values["effective_from"].set("2027-02-01")
        form.values["hourly_wage_krw"].set("13000")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(view.save())
        self.assertEqual(self.query("SELECT effective_from,effective_to,hourly_wage_krw FROM employment_terms ORDER BY effective_from"),
                         [("2027-01-01","2027-02-01",12000),("2027-02-01","2027-04-01",13000)])
        self.assertIn("12,000원",view.summary.cget("text"))
        self.assertTrue(view.back())
        self.assertIsNone(page.terms_view)
        self.assertIn(self.employee.employee_id,page.table.selected_ids())

    def test_future_calendar_indefinite_toggle_and_validation(self):
        _,_,view=self.open_contracts("manager",NEW_PASSWORD)
        form=self.fill_new(view,wage="wrong",start="2027-02-01",indefinite=True)
        self.assertTrue(form.end_picker.field.instate(["disabled"]))
        self.assertIsNone(form.end_picker.open())
        popup=form.start_picker.open()
        self.assertTrue(popup.navigate(2))
        popup.day_buttons[date(2027,4,1)].invoke()
        self.assertEqual(form.values["effective_from"].get(),"2027-04-01")
        with patch("app.gui.pages.employment_terms.confirm_save") as confirm:
            self.assertFalse(view.save())
            confirm.assert_not_called()
        form.values["hourly_wage_krw"].set("12000")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(view.save())
        self.assertEqual(self.query("SELECT effective_to FROM employment_terms"),[(None,)])
        self.assertIn("없음",view.summary.cget("text"))
        term_id,=view.table.tree.get_children()
        self.assertEqual(view.table.tree.item(term_id,"values")[-1],"시작 예정")

    def test_cancel_overlap_and_conflict(self):
        app,_,view=self.open_contracts()
        self.fill_new(view)
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=False):
            self.assertFalse(view.save())
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertTrue(view.save())
        self.fill_new(view)
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertFalse(view.save())
        self.assertIn("겹칩니다",view.form.error.cget("text"))
        self.assertTrue(view.cancel())
        term_id,=view.table.tree.get_children()
        view.table.tree.selection_set(term_id)
        self.assertTrue(view.open_correct())
        service=EmploymentTermService(app.session_access)
        before=service.get(term_id)
        service.update(term_id,replace(before.as_input(),hourly_wage_krw=13500),expected=before)
        view.form.values["hourly_wage_krw"].set("14500")
        with patch("app.gui.pages.employment_terms.confirm_save",return_value=True):
            self.assertFalse(view.save())
        self.assertIn("다시",view.form.error.cget("text"))
        self.assertEqual(service.get(term_id).hourly_wage_krw,13500)

    def test_navigation_and_expiry_close_calendar_and_discard(self):
        app,page,view=self.open_contracts()
        form=self.fill_new(view)
        popup=form.start_picker.open()
        app.show_page("home")
        self.root.update()
        self.assertFalse(popup.winfo_exists())
        self.assertIsNone(page.terms_view)
        app.show_page("employees")
        page.table.tree.selection_set(self.employee.employee_id)
        self.assertTrue(page.open_terms())
        view=page.terms_view
        self.fill_new(view)
        def expire(*_):
            self.elapsed+=11
            self.controller._check_session(self.controller._session_access)
            return True
        with patch("app.gui.pages.employment_terms.confirm_save",side_effect=expire):
            self.assertFalse(view.save())
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"),[(0,)])
