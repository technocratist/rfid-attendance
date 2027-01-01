"""STEP 22-B navigation polish: no Go button, shared month controls."""
from datetime import date
import unittest
import test_admin_overall_schedule_calendar as overall
import test_admin_employee_schedule_calendar as personal
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
from app.models.calendar_query import CalendarQueryCriteria
from test_admin_login import tk


class NavigationCallbacks(overall.Fixture):
    def page(self):
        return overall.CallbackTests.page(self)

    def test_year_focus_out_applies_new_year_once(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.year.set("2028")
        self.assertTrue(p._apply_year_on_focus_out())
        self.assertEqual((p.nav.year,p.nav.month),(2028,1))
        self.assertEqual(p.query_loader.call_count,2)
        self.assertFalse(p._apply_year_on_focus_out())
        self.assertEqual(p.query_loader.call_count,2)

    def test_incomplete_year_no_query_and_today_recovers(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.year.set("202")
        self.assertFalse(p._apply_year_on_focus_out())
        self.assertEqual(p.query_loader.call_count,1)
        self.assertEqual(p.nav.selected_date,overall.TODAY)
        self.assertIsNone(p._snapshot)
        self.assertFalse(p.move(1))
        self.assertEqual(p.query_loader.call_count,1)
        self.assertTrue(p.go_today())
        self.assertEqual(p.nav.selected_date,overall.TODAY)

    def test_previous_next_use_pending_valid_year(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.year.set("2028")
        self.assertTrue(p.move(-1))
        self.assertEqual((p.nav.year,p.nav.month),(2027,12))
        self.assertEqual(p.query_loader.call_count,2)
        self.assertTrue(p.move(1))
        self.assertEqual((p.nav.year,p.nav.month),(2028,1))
        self.assertEqual(p.query_loader.call_count,3)

    def test_boundary_failure_does_not_mutate_navigation(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.year.set("1970")
        self.assertFalse(p.move(-1))
        self.assertEqual(p.nav.selected_date,overall.TODAY)
        self.assertEqual(p.query_loader.call_count,1)
        self.assertIsNone(p._snapshot)

    def test_hidden_focus_out_does_not_query(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.year.set("2028")
        p.on_hide()
        self.assertFalse(p._apply_year_on_focus_out())
        self.assertEqual(p.query_loader.call_count,1)

    def test_personal_calendar_retains_exact_employee_scope(self):
        p=personal.CallbackTests.page(self)
        self.assertTrue(p.refresh())
        p.year.set("2028")
        self.assertTrue(p._apply_year_on_focus_out())
        self.assertEqual(p.query_loader.call_args.args,(CalendarQueryCriteria(2028,1,employee_id="a"),))
        self.assertFalse(p._apply_year_on_focus_out())
        self.assertTrue(p.move(1))
        self.assertEqual(p.query_loader.call_args.args,(CalendarQueryCriteria(2028,2,employee_id="a"),))


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealNavigationControls(overall.Fixture):
    def test_button_order_on_both_calendars(self):
        try:root=tk.Tk()
        except tk.TclError:self.skipTest("No graphical display")
        self.addCleanup(root.destroy)
        root.geometry("1500x900")
        from app.gui.theme import Theme
        theme=Theme(root)
        for cls,extra in ((OverallScheduleCalendar,{}),
                          (EmployeeScheduleCalendar,{"employee_id":"a","on_back":lambda:True})):
            p=cls(root,theme,overall.SPEC,lambda _:None,query_loader=self.cal.month,
                  authorize=self.access.require_session,today=lambda:overall.TODAY,**extra)
            p.pack(fill="both",expand=True)
            p.on_show();root.update()
            order=p.year_entry.master.pack_slaves()
            self.assertEqual(order[0],p.year_entry)
            self.assertEqual(order[2],p.month_box)
            self.assertEqual(order[4:],[p.prev,p.next,p.today_button,p.refresh_button])
            self.assertFalse("goto" in p.__dict__)
            p.year.set("2028")
            p.year_entry.event_generate("<FocusOut>")
            root.update()
            self.assertEqual(p.nav.year,2028)
            p.month.set("03")
            p.month_box.event_generate("<<ComboboxSelected>>")
            root.update()
            self.assertEqual(p.nav.month,3)
            p.prev.invoke()
            self.assertEqual((p.nav.year,p.nav.month),(2028,2))
            p.next.invoke()
            self.assertEqual((p.nav.year,p.nav.month),(2028,3))
            p.on_close();p.destroy()
