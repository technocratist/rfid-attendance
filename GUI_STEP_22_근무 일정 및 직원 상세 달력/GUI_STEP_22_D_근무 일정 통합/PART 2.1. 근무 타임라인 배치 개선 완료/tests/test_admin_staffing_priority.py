"""STEP 22-D 2.1 — keep staffing visible before tables and comparisons."""
from contextlib import ExitStack
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import tkinter as tk

from app.gui.pages import overall_schedule_calendar as overall
from app.gui.pages import employee_schedule_calendar as personal
from app.gui.theme import Theme
from app.gui.navigation import PAGES


class StaffingPriorityTests(TestCase):
    def check_layout(self, module, cls):
        page=object.__new__(cls)
        page.detail_card=Mock()
        page.theme=Mock()
        page.include_issues=Mock()
        page.open_employee=Mock()
        with ExitStack() as stack:
            for mod,key in ((overall,"label"),(overall,"StaffingTimeline"),(overall,"checkbutton"),(overall,"button"),
                            (module,"DataTable"),(personal,"label")):
                stack.enter_context(patch.object(mod,key,side_effect=lambda *a,**kw: Mock()))
            page._build_detail()
            widgets=[page.day_summary,page.day_issues,page.timeline_title,page.timeline,page.table]
            if module is personal:
                widgets.append(page.contract_history)
            else:
                self.assertEqual(page.employee_button.grid.call_args.kwargs["row"],6)
            rows=[w.grid.call_args.kwargs["row"] for w in widgets]
            self.assertEqual(rows,sorted(set(rows)))
            self.assertEqual(page.timeline.grid.call_args.kwargs["columnspan"],2)
            self.assertLess(rows[4],8)
            if module is personal:self.assertGreater(rows[-1],8)

    def test_overall(self):
        self.check_layout(overall,overall.OverallScheduleCalendar)

    def test_personal(self):
        self.check_layout(personal,personal.EmployeeScheduleCalendar)

    def test_date_scrolls_to_staffing(self):
        for wide,offset in ((True,0),(False,0.4)):
            p=object.__new__(overall.OverallScheduleCalendar)
            p._visible=True
            p._snapshot=object()
            p._cells=[SimpleNamespace(number=12)]
            p._wide=wide
            p.nav,p.scroller,p.content,p.detail_card=Mock(),Mock(),Mock(),Mock()
            p.authorize,p._render_cells,p._render_selected=Mock(),Mock(),Mock(return_value=True)
            p.detail_card.winfo_y.return_value=400
            p.content.winfo_height.return_value=1000
            self.assertTrue(p._select_slot(0))
            p.scroller.yview_moveto.assert_called_once_with(offset)

    def test_tk_grid_order_with_editor_and_comparison(self):
        try:root=tk.Tk()
        except tk.TclError:self.skipTest("Tk display required")
        self.addCleanup(root.destroy)
        theme=Theme(root)
        spec=next(s for s in PAGES if s.key=="schedules")
        for cls,opts in ((overall.OverallScheduleCalendar,dict(open_employee=Mock())),
                         (personal.EmployeeScheduleCalendar,dict(employee_id="a",on_back=Mock()))):
            page=cls(root,theme,spec,Mock(),query_loader=Mock(),authorize=Mock(),
                     comparison_loader=Mock(),edit_operation=Mock(),today=lambda:date(2027,1,4),**opts)
            page.pack(fill="both",expand=True)
            root.update_idletasks()
            self.assertLess(page.timeline.winfo_y(),page.table.winfo_y())
            self.assertLess(page.table.winfo_y(),page.comparison.winfo_y())
            page.destroy()
