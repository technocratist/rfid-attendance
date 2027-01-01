"""STEP 22-C 3. Both calendar projections, schedule commands, protection and audit."""
from dataclasses import replace
from datetime import date
import tkinter as tk
from unittest.mock import Mock, patch

from app.gui.components.schedule_editor import ScheduleEditorDialog, eligible
from app.gui.components.substitution_dialog import SubstitutionDialog
from app.gui.employee_calendar_policy import individual_cells, month_summary, personal_rows
from app.gui.schedule_calendar_policy import CalendarNavigation, transfer_lines, daily_rows, color_rows
from app.models.calendar_query import CalendarDayStatus, CalendarQueryCriteria as Q
from app.models.employee import EmployeeStateError
from app.models.work_schedule import WorkScheduleConflict
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.employee_service import EmployeeService
from app.services.schedule_editor_service import ScheduleEditorService
from test_admin_substitution_gui import Setup, B, C, DAY, CATEGORY
import test_admin_employee_schedule_calendar as personal

DATE = date.fromisoformat(DAY)


class IntegrationTests(Setup):
    def calendar(self, eid=None):
        return self.cal.month(Q(2027,1,employee_id=eid))

    def cell(self, employee):
        return next(c for c in individual_cells(CalendarNavigation.at(DATE),employee,DATE) if c.number==4)

    def test_full_coverage_no_absence_or_duplicate_staffing(self):
        self.op("register",self.snap,replace(B,pause="11:00",resume="11:30"))
        a,b,all_staff = (self.calendar(i) for i in ("a","b",None))
        self.assertIn("전체 대체",self.cell(a.employees[0]).text)
        self.assertEqual(a.employees[0].days[3].status,CalendarDayStatus.SUBSTITUTED)
        self.assertEqual(a.statistics.net_seconds,0)
        self.assertEqual(b.statistics.substitute_net_seconds,19800)
        self.assertEqual(all_staff.days[3].statistics.employee_count,1)
        self.assertEqual(len(daily_rows(all_staff.days[3])),1)
        for view in (a,b,all_staff):
            text = transfer_lines(view.days[3])
            self.assertEqual(text.count("→"),1)
            self.assertIn("김민수 (001) → 김민수 (002)",text)
            self.assertIn("슈퍼스타코인 강남 1호점",text)
            self.assertNotIn(B.detail,repr(view))
        for table in ("work_day_status","attendance_records","payroll","attendance_events"):
            self.assertEqual(self.query("SELECT count(*) FROM "+table),[(0,)])

    def test_split_change_replace_cancel_both_calendars_audit(self):
        x = self.op("register",self.snap,replace(B,start="09:00",end="12:00"))
        y = self.op("register",x,replace(C,start="12:00",end="15:00"))
        self.assertEqual(self.calendar("a").statistics.net_seconds,0)
        z = self.op("cancel",y,y.active[1].substitution_id,reason="비공개취소")
        a = self.calendar("a")
        self.assertIn("부분 대체",self.cell(a.employees[0]).text)
        self.assertEqual(a.statistics.net_seconds,10800)
        self.assertNotIn("(003)",transfer_lines(a.days[3]))
        cmd = replace(B,start="09:30",end="11:30")
        z = self.op("modify",z,z.active[0].substitution_id,cmd,reason="조정")
        z = self.op("replace",z,z.active[0].substitution_id,replace(cmd,employee_id="c"),reason="변경")
        note = transfer_lines(self.calendar("a").days[3])
        self.assertIn("(003)",note)
        self.assertNotIn("(002)",note)
        self.assertEqual(self.calendar("b").statistics.substitute_net_seconds,0)
        self.assertEqual(self.calendar("c").statistics.substitute_net_seconds,7200)
        self.op("cancel",z,z.active[0].substitution_id,reason="원복")
        self.assertEqual(self.calendar("a").statistics.normal_net_seconds,21600)
        self.assertEqual(transfer_lines(self.calendar().days[3]),"")
        logs = AdminAuditQueryService(self.access).load(AuditQuery(category=CATEGORY))
        self.assertEqual(len(logs.rows),8)
        self.assertNotIn("비공개취소",str(logs))

    def test_normal_and_substitute_separate_totals_colors(self):
        self.shift("own","b",DAY,"07:00","09:00",kind="CONTRACTED")
        state = self.op("register",self.snap,replace(B,start="10:00",end="13:00"))
        v = self.calendar("b")
        txt = month_summary(v.statistics)
        self.assertIn("정상 2:00",txt)
        self.assertIn("대타 3:00",txt)
        self.assertEqual(v.statistics.work_day_count,1)
        self.assertEqual(self.cell(v.employees[0]).tone,"substitute")
        table = Mock()
        ids = dict(personal_rows(v.employees[0].days[3],v.days[3]))
        table.tree.exists.side_effect = ids.__contains__
        color_rows(table,v.days[3])
        table.tree.item.assert_any_call("shift:own",tags=("normal",))
        table.tree.item.assert_any_call("shift:"+state.active[0].replacement_schedule_id,tags=("substitute",))
        self.assertEqual(len(self.calendar("a").days[3].timeline_shifts[0].segments),2)

    def test_scoped_lookup_keeps_counterpart_under_filter(self):
        self.second_branch()
        self.op("register",self.snap,B)
        view = self.cal.month(Q(2027,1,workplace_code="SS_GN1",keyword="001"))
        self.assertEqual([e.employee.employee_id for e in view.employees],["a"])
        self.assertIn("(002)",transfer_lines(view.days[3]))
        self.assertNotIn("foreign",repr(view))

    def test_midnight_month_end_and_carry(self):
        self.shift("n","a","2027-01-31","22:00","03:00",kind="CONTRACTED")
        self.op("register",self.op("load","n"),replace(B,pause="00:30",resume="01:00"))
        jan = self.calendar("b")
        self.assertIn("익일 03:00",transfer_lines(jan.days[-1]))
        self.assertEqual(jan.statistics.substitute_net_seconds,16200)
        feb = self.cal.month(Q(2027,2,employee_id="b"))
        self.assertIn("전일 22:00",transfer_lines(feb.days[0]))
        self.assertTrue(feb.days[0].timeline_shifts)
        self.assertEqual(feb.statistics.substitute_net_seconds,0)

    def test_regeneration_preserves_transfer(self):
        day = "2027-01-11"
        self.batch.apply("a",day,day,expected=self.batch.preview("a",day,day))
        row, = self.op("originals","a",day)
        state = self.op("register",self.op("load",row.schedule_id),B)
        preview = self.batch.preview("a",day,day)
        self.assertTrue(any("SUBSTITUTION_LINKED" in c.reasons for c in preview.changes))
        self.batch.apply("a",day,day,expected=preview)
        self.assertEqual(self.op("load",row.schedule_id),state)

    def test_edit_off_and_cancel_protected_on_both_sides(self):
        self.op("register",self.snap,B)
        editor = ScheduleEditorService(self.access)
        for eid in ("a","b"):
            snap = editor.load_day(eid,DAY)
            row, = snap.rows
            self.assertIn(row.schedule_id,snap.linked)
            self.assertEqual(eligible(snap,row),eid=="a")
            for action in ("EDIT","OFF","CANCEL"):
                with self.assertRaises(WorkScheduleConflict):
                    editor.change(snap,action,"테스트",schedule_id=row.schedule_id,start="10:00",end="11:00")

    def test_personnel_actions_require_resolution(self):
        state = self.op("register",self.snap,B)
        employees = EmployeeService(self.access)
        for eid in ("a","b"):
            e = employees.get(eid)
            for status,last in (("INACTIVE",None),("RESIGNED","2027-01-03")):
                with self.assertRaisesRegex(EmployeeStateError,"대타"):
                    employees.update(eid,replace(e.as_input(),status=status,resigned_on=last),expected_revision=e.revision)
            with self.assertRaisesRegex(EmployeeStateError,"대타"):
                employees.delete(eid,expected_revision=e.revision)
        self.op("cancel",state,state.active[0].substitution_id,reason="정리")
        employees.update("b",replace(e.as_input(),status="INACTIVE"),expected_revision=e.revision)
        self.assertEqual(employees.get("b").status,"INACTIVE")

    def editor_stub(self):
        dlg = object.__new__(ScheduleEditorDialog)
        dlg._finished = False
        dlg.snapshot = ScheduleEditorService(self.access).load_day("a",DAY)
        dlg.selected = Mock(return_value=dlg.snapshot.rows[0])
        dlg.substitution_operation = self.op
        dlg.day,dlg.theme,dlg.notice,dlg._finish,dlg.cancel = DAY,Mock(),Mock(),Mock(),Mock()
        return dlg

    def test_quick_register_does_not_silently_switch_selection(self):
        dlg = self.editor_stub()
        editor = ScheduleEditorService(self.access)
        editor.change(dlg.snapshot,"EDIT","변경",schedule_id="normal",start="10:00",end="15:00")
        with patch("app.gui.components.substitution_dialog.SubstitutionDialog") as pop:
            self.assertFalse(dlg.quick_register())
            pop.assert_not_called()
        self.assertFalse(self.op("search"))

    def test_quick_register_full_and_expired(self):
        self.op("register",self.snap,B)
        dlg = self.editor_stub()
        self.assertFalse(dlg.quick_register())
        self.assertIn("전체 대체",dlg.notice.configure.call_args.kwargs["text"])
        self.access.auth.logout()
        self.assertFalse(dlg.quick_register())
        dlg.cancel.assert_called_once()

    def test_roster_quick_register_refresh_and_restore_filters(self):
        roster = personal.CallbackTests.roster(self)
        roster.substitution_operation = self.op
        page = personal.CallbackTests.page(self)
        page.grid,page.destroy,page.editor,page.theme = Mock(),Mock(),None,Mock()
        with patch("app.gui.pages.employee_schedule_calendar.EmployeeScheduleCalendar",return_value=page) as ctor:
            self.assertTrue(roster.open_selected_calendar())
            page.substitution_operation = ctor.call_args.kwargs["substitution_operation"]
        page.edit_operation = Mock()
        def launch():
            dlg = self.editor_stub()
            dlg.substitution_operation = dialog.call_args.kwargs["substitution_operation"]
            return dlg.quick_register()
        def save():
            self.op("register",quick.call_args.kwargs["snapshot"],B)
            return True
        with patch("app.gui.components.schedule_editor.ScheduleEditorDialog") as dialog,\
             patch("app.gui.components.substitution_dialog.SubstitutionDialog") as quick:
            dialog.return_value.show.side_effect = launch
            quick.return_value.show.side_effect = save
            self.assertTrue(page.open_editor())
        self.assertIn("전체 대체",page.day_summary.configure.call_args.kwargs["text"])
        self.assertFalse(page.timeline.set_day.call_args.args[0].timeline_shifts)
        self.assertTrue(roster._return_from_calendar())
        roster._load.assert_called_once_with("김",None,25,workplace="SS_GN1")


    def test_cancelled_replacement_keeps_type_but_no_active_transfer(self):
        state = self.op("register",self.snap,B)
        link = state.active[0]
        self.op("cancel",state,link.substitution_id,reason="취소")
        view = self.calendar("b")
        item = view.employees[0].days[3]
        self.assertEqual(item.shifts[0].kind,"SUBSTITUTE")
        self.assertFalse(item.shifts[0].segments)
        self.assertFalse(item.shifts[0].transfers)
        self.assertEqual(view.statistics.substitute_net_seconds,0)
        self.assertIn(link.replacement_schedule_id,ScheduleEditorService(self.access).load_day("b",DAY).cancelled_substitutes)


class DesktopTests(Setup):
    def test_quick_form_and_guarded_buttons(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.addCleanup(root.destroy)
        from app.gui.theme import Theme
        theme = Theme(root)
        state = self.op("register",self.snap,replace(B,start="09:00",end="11:00"))
        form = SubstitutionDialog(root,theme,self.op,self.people,DAY,snapshot=state)
        self.assertEqual([t.get() for t in form.times],["11:00","15:00","",""])
        self.assertNotIn("a",[p.employee_id for p in form.picker.options])
        form.cancel()
        editor = ScheduleEditorService(self.access)
        dlg = ScheduleEditorDialog(root,theme,lambda method,*a:getattr(editor,method)(*a),
                                   DAY,self.people,"a",substitution_operation=self.op)
        self.assertTrue(dlg.reload())
        dlg.table.tree.selection_set("normal")
        dlg.choose()
        self.assertTrue(dlg.buttons["EDIT"].instate(["disabled"]))
        self.assertFalse(dlg.quick.instate(["disabled"]))
        dlg.cancel()
