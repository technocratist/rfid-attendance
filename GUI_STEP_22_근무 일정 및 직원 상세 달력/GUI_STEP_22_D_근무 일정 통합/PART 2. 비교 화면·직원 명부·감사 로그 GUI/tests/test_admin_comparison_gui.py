"""22-D 2. Display projections, protected controllers, SQLite and Tk smoke tests."""
import tkinter as tk
import unittest
from datetime import date
from dataclasses import replace
from unittest.mock import Mock,patch
from types import SimpleNamespace as NS
from app.gui.comparison_policy import (signed,day_rows,flag_text,measures,roster_page,
                                        roster_values,FLAGS,FIELDS)
from app.gui.components.schedule_comparison import ScheduleComparisonPanel
from app.gui.pages.monthly_substitutions import MonthlyRoster
from app.gui.pages.attendance import AttendancePage
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
from app.gui.pages.substitutions import SubstitutionListView
from app.gui.schedule_calendar_policy import CalendarNavigation
from app.gui.theme import Theme
from app.models.auth import SessionRequired,AdminPermissionDenied
from app.models.attendance_query import AttendanceQueryError
from app.models.schedule_comparison import ScheduleReviewFlag as F,ScheduleComparisonCriteria as Q
from app.services.schedule_comparison_service import ScheduleComparisonService
from app.services.admin_audit_query import AdminAuditQueryService,AuditQuery,SCHEDULE_GROUP
from app.services.attendance_query_service import AttendanceQueryService
from test_admin_substitution_gui import Setup,B,C,SPEC
from test_admin_schedule_comparison import START,END,NOW
DAY=date(2027,1,4)


class DisplayTests(unittest.TestCase):
    def test_delta_units_and_sign(self):
        self.assertEqual([signed(x) for x in (None,0,600,-601,360001)],
                         ["—","0:00","+0:10","−0:10:01","+100:00:01"])

    def test_all_flags_translated(self):
        self.assertEqual(set(FLAGS),set(F))
        self.assertEqual(flag_text(NS(flags={F.REVIEW_REQUIRED})),"검토 필요")

    def test_global_sort_then_page_null_last(self):
        values=[NS(actual_seconds=n) for n in [None,36000,32400]+list(range(58))]
        first,i,n=roster_page(values,"actual_seconds",True,0)
        self.assertEqual((first[0].actual_seconds,first[1].actual_seconds,i,n),(36000,32400,0,3))
        last,i,n=roster_page(values,"actual_seconds",False,80)
        self.assertEqual((i,len(last),last[-1].actual_seconds),(2,1,None))
        self.assertEqual(roster_page([],"name",False,-2),([],0,1))
        with self.assertRaises(ValueError):roster_page(values,"uid",True,0)

    def test_invalidated_roster_has_no_drill_target(self):
        roster=object.__new__(MonthlyRoster)
        roster.host=Mock()
        roster.table=Mock()
        roster.message=Mock()
        roster.counter=Mock()
        roster.child=None
        roster.items=(Mock(),)
        roster.invalidate()
        roster.open_child("history")
        self.assertFalse(roster.items)
        roster.message.configure.assert_called_with(text="직원을 선택하세요.",fg=unittest.mock.ANY)

    def test_mismatched_attendance_employee(self):
        page=Mock()
        page.scope_request.return_value=NS(employee_id="other")
        with self.assertRaises(AttendanceQueryError):
            AttendancePage.open_comparison_record(page,NS(employee_id="a"))
        page.refresh.assert_not_called()

    def test_second_page_exact_selection(self):
        page=Mock()
        page.scope_request.return_value=NS(employee_id="a")
        page.today.return_value=DAY
        page._rows={"other":1}
        page.turn_page.side_effect=lambda n:page._rows.update(r=1) or True
        with patch("app.gui.pages.attendance.start_live"):
            self.assertTrue(AttendancePage.open_comparison_record(page,NS(employee_id="a",
                            work_date=DAY.isoformat(),record_id="r")))
        page._set_period.assert_called_with("day",DAY)
        page.table.tree.selection_set.assert_called_once_with("r")

    def test_child_cleanup(self):
        calendar=object.__new__(OverallScheduleCalendar)
        frame,page,old=Mock(),Mock(),Mock()
        calendar._drill=(frame,page,[old])
        calendar.close_attendance()
        calendar.close_attendance()
        page.on_close.assert_called_once()
        frame.destroy.assert_called_once()
        old.grid.assert_called_once()

    def test_roster_navigation(self):
        roster=object.__new__(MonthlyRoster)
        roster.nav=CalendarNavigation.at(date(2027,1,31))
        roster.year,roster.month,roster.refresh=Mock(),Mock(),Mock()
        roster.year.get.return_value="2027"
        roster.month.get.return_value="01"
        roster.move(1)
        self.assertEqual(roster.nav.selected_date,date(2027,2,28))
        roster.month.set.assert_called_with("02")
        roster.close_child,roster.grid=Mock(),Mock()
        roster.back()
        roster.refresh.assert_called_with(keep=True)


class ProjectionTests(Setup):
    def setUp(self):
        super().setUp()
        self.service=ScheduleComparisonService(self.access,now=lambda:NOW)

    def panel(self):
        p=object.__new__(ScheduleComparisonPanel)
        p.table,p.status,p.details,p.badge,p.go,p.picker=[Mock() for _ in range(6)]
        p.authorize=self.access.require_session
        p.loader=Mock(side_effect=self.service.month)
        p.opener=Mock(return_value=True)
        p.table.selected_ids.return_value=("0",)
        p.load(Q(2027,1))
        return p

    def test_exact_time_and_review(self):
        self.record("x","a",START+600,END-600)
        view=self.service.month(Q(2027,1))
        (r,values),=day_rows(view,DAY)
        self.assertIn("김민수 (001)",values)
        self.assertIn("지각 의심",values[1])
        self.assertIn("조퇴 의심",values[1])
        self.assertEqual(values[-3:],("+0:10","−0:10","—"))
        self.assertEqual(list(measures(r))[-1][2],"미확정")

    def test_month_cache_split_and_return(self):
        self.record("x","a",START,START+3600)
        self.record("y","a",END-3600,END)
        p=self.panel()
        p.show_day(DAY)
        p.picker.current.return_value=1
        self.assertTrue(p.open_record())
        self.assertEqual(p.opener.call_args.args[0].record_id,"y")
        p.show_day(DAY)
        p.picker.current.assert_called_with(1)
        p.show_day(date(2027,1,5))
        self.assertFalse(p.rows)
        self.assertEqual(p.loader.call_count,1)
        self.assertFalse(p.open_record())

    def test_expiry_clears_selection(self):
        self.record("x","a",START,END)
        p=self.panel()
        p.show_day(DAY)
        p.picker.current.return_value=0
        self.access.auth.logout()
        self.assertFalse(p.open_record())
        p.opener.assert_not_called()
        self.assertIsNone(p.view)
        self.assertFalse(p.rows)

    def test_month_mismatch_fails_closed(self):
        p=self.panel()
        p.loader=Mock(return_value=p.view)
        p.load(Q(2027,2))
        self.assertIsNone(p.view)
        self.assertFalse(p.rows)

    def test_night_and_neighbor_month(self):
        self.shift("x","b","2027-01-31","22:00","02:00")
        from test_admin_attendance_query import ts
        t=ts("2027-02-01 00:01")
        self.record("night","b",t,t+3600)
        view=self.service.month(Q(2027,1))
        (r,v),=day_rows(view,date(2027,1,31))
        self.assertIn("익일",v[2])
        self.assertIn("익일",v[3])
        self.assertEqual(r.records[0].work_date,"2027-02-01")

    def test_audit_link_in_both_directions(self):
        a=self.op("register",self.snap,B)
        old=a.active[0].substitution_id
        state=self.op("replace",a,old,C,reason="개인상세사유")
        new=state.active[0].substitution_id
        audit=AdminAuditQueryService(self.access)
        logs=audit.load(AuditQuery(category=SCHEDULE_GROUP,action="SUBSTITUTION_REPLACE"))
        self.assertEqual(len(logs.rows),2)
        self.assertIn("교체 후 연결 "+new,str(logs))
        self.assertIn("이전 연결 "+old,str(logs))
        self.assertNotIn("개인상세사유",str(logs))
        self.assertNotIn(B.detail,str(logs))
        all_rows=audit.load(AuditQuery(category=SCHEDULE_GROUP))
        self.assertEqual({r.category for r in all_rows.rows},{"근무 일정 관리","대타근무 관리"})

    def test_general_audit_denied(self):
        _,access,_=self.manager()
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(access).load(AuditQuery(category=SCHEDULE_GROUP))

    def test_history_employee_id_and_read_only(self):
        self.op("register",self.snap,B)
        page=object.__new__(SubstitutionListView)
        page.operation=self.op
        page.visible=True
        page.buttons={}
        page.first,page.last,page.state_box,page.status,page.table= [Mock() for _ in range(5)]
        page.table.selected_ids.return_value=()
        page.start,page.end,page.keyword=Mock(),Mock(),Mock()
        page.start.get.return_value="2027-01-01"
        page.end.get.return_value="2027-01-31"
        page.keyword.get.return_value=""
        page.state_box.current.return_value=0
        for eid,n in (("a",0),("b",1)):
            page.replacement_id=eid
            page.refresh()
            self.assertEqual(len(page.rows),n)
            self.assertFalse(page.open_dialog("register"))

    def test_substitution_roster_missing(self):
        self.op("register",self.snap,B)
        s,=self.service.month(Q(2027,1,employee_id="b")).statistics
        row=dict(zip(FIELDS,roster_values(s)))
        self.assertEqual((row["employee_code"],row["has_substitution"],row["planned_seconds"],
                          row["actual_seconds"],row["pending_count"]),("002","있음","6:00","미확정","1"))


class DesktopTests(Setup):
    def setUp(self):
        super().setUp()
        try:self.root=tk.Tk()
        except tk.TclError:self.skipTest("Tk display required")
        self.root.geometry("1500x900")
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(self.close)
        self.theme=Theme(self.root)
        self.service=ScheduleComparisonService(self.access,now=lambda:NOW)
        self.read=AttendanceQueryService(self.access,now=lambda:NOW)

    def close(self):
        self.root.destroy()
        self.assertFalse(self.errors)

    def factory(self,parent,record):
        return AttendancePage(parent,self.theme,SPEC,lambda _:None,
            authorize=self.access.require_session,today=lambda:DAY,query_loader=self.read.search,
            event_loader=self.read.events,detail_loader=self.read.event_detail,
            scope_request=lambda:self.read.employee_scope(record.employee_id))

    def test_calendar_to_record_back(self):
        self.record("first","a",START,START+600)
        self.record("second","a",END-3600,END)
        for cls,args in ((OverallScheduleCalendar,{}),
                         (EmployeeScheduleCalendar,dict(employee_id="a",on_back=lambda:None))):
            page=cls(self.root,self.theme,SPEC,lambda _:None,query_loader=self.cal.month,
                     authorize=self.access.require_session,today=lambda:DAY,
                     comparison_loader=self.service.month,attendance_factory=self.factory,**args)
            page.pack(fill="both",expand=True)
            page.on_show()
            self.root.update()
            p=page.comparison
            self.assertEqual(len(p.rows),1)
            p.picker.current(1)
            self.assertTrue(p.open_record())
            self.root.update()
            self.assertEqual(page._drill[1].table.selected_ids(),("second",))
            page.back_from_attendance()
            self.root.update()
            self.assertEqual(page.nav.selected_date,DAY)
            page.move(1)
            self.assertFalse(p.rows)
            page.on_close()
            page.destroy()

    def test_roster_history_month_back(self):
        self.op("register",self.snap,B)
        host=tk.Frame(self.root)
        host.pack(fill="both",expand=True)
        host.theme=self.theme
        host.authorize=self.access.require_session
        host.close_monthly=lambda:None
        host.comparison_loader=self.service.month
        host.substitution_operation=self.op
        host.spec=SPEC
        host.navigate=lambda _:None
        host.calendar_loader=self.cal.month
        host.attendance_factory=self.factory
        host.edit_operation=None
        roster=MonthlyRoster(host)
        roster.grid()
        roster.year.set("2027")
        roster.month.set("01")
        roster.keyword.set("김민수")
        self.assertTrue(roster.refresh())
        roster.sort("count")
        roster.table.tree.selection_set("b")
        roster.open_child("history")
        self.root.update()
        self.assertEqual(len(roster.child.rows),1)
        roster.back()
        self.assertEqual(roster.table.selected_ids(),("b",))
        roster.open_child("calendar")
        self.root.update()
        self.assertEqual(roster.child.employee_id,"b")
        roster.back()
        self.assertEqual(roster.keyword.get(),"김민수")
        self.assertEqual(roster.key,"count")
        self.assertEqual(roster.month.get(),"01")
