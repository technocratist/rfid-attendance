"""STEP 22-B 2-A: headless callback tests, v9 snapshots and actual Tk smoke tests."""
from contextlib import closing
from datetime import date
from unittest.mock import Mock, MagicMock, patch
import unittest

from app.database.connection import get_connection
from app.gui.application import AdminApplication
from app.gui.components.staffing_timeline import StaffingTimeline
from app.gui.navigation import PAGES
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
from app.gui.pages.schedule_workspace import ScheduleWorkspacePage
from app.gui.schedule_calendar_policy import (
    CalendarNavigation, WORKPLACE_LABELS, parse_month, cell_views, daily_rows, carry_count, duration,
)
from app.models.auth import SessionRequired
from app.models.calendar_query import CalendarQueryCriteria as Q, CalendarQueryValidationError, CalendarQueryUnavailable
from app.models.employment_term import EmploymentTermInput
from app.models.work_schedule import WeekdayTemplate, WorkScheduleInput
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.services.calendar_query_service import CalendarQueryService
from app.services.schedule_generation_service import ScheduleGenerationService
from test_admin_attendance_query import QueryFixture, ts
from test_admin_login import tk

TODAY=date(2027,1,4)
DATA=EmploymentTermInput("2027-01-01","2027-02-01",12000,"FIXED",
    5*3600,1,conditions_confirmed=1,weekday_templates=(WeekdayTemplate(0,540,900,720,780),))
SPEC=next(p for p in PAGES if p.key=="schedules")


class NavigationTests(unittest.TestCase):
    def test_move_month_leap_and_year_boundaries(self):
        nav=CalendarNavigation(2028,1,31)
        nav.move(1)
        self.assertEqual(nav.selected_date,date(2028,2,29))
        nav.move(11)
        self.assertEqual(nav.selected_date,date(2029,1,29))
        nav.select_month(1970,1)
        with self.assertRaises(CalendarQueryValidationError):nav.move(-1)
        nav.select_month(9998,12)
        with self.assertRaises(CalendarQueryValidationError):nav.move(1)
        nav.today(TODAY)
        self.assertEqual(nav.selected_date,TODAY)

    def test_parse_and_validation_before_mutation(self):
        nav=CalendarNavigation.at(TODAY)
        self.assertEqual(parse_month("2027","02"),(2027,2))
        for value in (("abc","01"),("２０２７","01"),("2027","13"),("9999","01"),("2027"," 1")):
            with self.assertRaises(CalendarQueryValidationError):parse_month(*value)
        with self.assertRaises(CalendarQueryValidationError):nav.select_day(32)
        self.assertEqual(nav.selected_date,TODAY)
        with self.assertRaises(CalendarQueryValidationError):nav.select_month(2027,13)
        self.assertEqual(nav.selected_date,TODAY)

    def test_filters_and_blank_cells(self):
        nav=CalendarNavigation.at(TODAY)
        q=nav.criteria("슈퍼스타코인 강남 1호점","아르바이트"," 김 ")
        self.assertEqual(q,Q(2027,1,workplace_code="SS_GN1",keyword="김",position="아르바이트"))
        cells=cell_views(nav,None,TODAY)
        self.assertEqual(len(cells),42)
        self.assertEqual([s.number for s in cells if s.number],list(range(1,32)))
        self.assertTrue(next(s for s in cells if s.number==4).selected)
        self.assertIn("—",next(s for s in cells if s.number==4).text)
        with self.assertRaises(CalendarQueryValidationError):nav.criteria("OTHER","전체 직책","")
        with self.assertRaises(CalendarQueryValidationError):nav.criteria("전체 소속","전체 직책","x"*101)

    def test_duration_unknown_preserved(self):
        self.assertEqual(duration(None),"확인 필요")
        self.assertEqual(duration(3601),"1:00:01")


class Fixture(QueryFixture):
    VERSION=9
    def setUp(self):
        super().setUp()
        self.cal=CalendarQueryService(self.access)
        self.batch=ScheduleGenerationService(self.access)
        self.employee("a","김민수","001")
        self.employee("b","박준범","002","SS_GN2")
        self.employee("c","이서연","003",None)
        self.write("UPDATE employees SET position='아르바이트',revision=revision+1 WHERE employee_id='a'")
        self.write("UPDATE employees SET position='정규직',revision=revision+1 WHERE employee_id='b'")
        clock=patch("app.services.schedule_sync_policy.today_kst",return_value=date(2027,1,1))
        clock.start();self.addCleanup(clock.stop)
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            EmploymentTermRepository(conn).insert("b","a","a-term",DATA)
            conn.commit()

    def shift(self,ident,employee,day,start,end,*,kind="EXTRA",minutes=0,bounds=None):
        s,e=ts(day+" "+start),ts(day+" "+end)
        if e<=s:e+=86400
        b0,b1=(None,None) if bounds is None else bounds
        value=WorkScheduleInput(day,s,e,minutes*60,e-s-minutes*60 if kind=="CONTRACTED" else 0,
                                kind,break_start_at=b0,break_end_at=b1)
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            result=WorkScheduleRepository(c).insert("b",employee,ident,value)
            c.commit()
        return result

    def populate(self):
        self.shift("night","b","2027-01-03","22:00","02:00",minutes=30)
        self.shift("normal","a","2027-01-04","09:00","12:00",kind="CONTRACTED",
                   minutes=30,bounds=(ts("2027-01-04 10:00"),ts("2027-01-04 10:30")))
        self.shift("extra","a","2027-01-04","13:00","15:00")
        self.shift("sub","b","2027-01-04","11:00","12:00")
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            WorkScheduleRepository(c).link_substitution("b","link","normal","sub",reason="test",admin_id=self.owner.admin_id)
            c.commit()

    def day(self):
        return self.cal.month(Q(2027,1)).days[3]


class ProjectionTests(Fixture):
    def test_cell_counts_missing_and_substitution(self):
        self.populate()
        month=self.cal.month(Q(2027,1))
        cells=cell_views(CalendarNavigation.at(TODAY),month,TODAY)
        d={c.number:c for c in cells if c.number}
        self.assertIn("2명",d[4].text)
        self.assertIn("정1·대1",d[4].text)
        self.assertIn("미생성 1",d[11].text)
        self.assertEqual(d[11].tone,"warning")
        self.assertEqual(d[5].tone,"empty")

    def test_multishift_carry_and_clipped_unknown_break(self):
        self.populate()
        day=self.day()
        rows=dict(daily_rows(day))
        self.assertEqual(set(rows),{"shift:normal","shift:extra","shift:night","shift:sub"})
        self.assertEqual(carry_count(day),1)
        self.assertEqual(day.statistics.employee_count,2)
        self.assertIn("전일 이월",rows["shift:night"][4])
        self.assertEqual(rows["shift:night"][5],"00:00~02:00")
        self.assertEqual(rows["shift:night"][7],"확인 필요")
        self.assertEqual(rows["shift:normal"][5],"09:00~11:00")
        self.assertEqual(rows["shift:normal"][6],"10:00~10:30")
        self.assertEqual(rows["shift:normal"][7],"1:30")
        self.assertEqual(rows["shift:sub"][4],"대타")

    def test_missing_optional_row_does_not_count_as_employee(self):
        day=self.day()
        self.assertEqual(day.statistics.employee_count,0)
        self.assertEqual(daily_rows(day),())
        rows=dict(daily_rows(day,include_issues=True))
        self.assertIn("issue:a",rows)
        self.assertIn("미생성",rows["issue:a"][4])
        self.assertIn("(계약)",rows["issue:a"][5])

    def test_filter_chain_and_read_only(self):
        self.populate()
        before=self.query("SELECT * FROM work_schedules")
        nav=CalendarNavigation.at(TODAY)
        for wp,pos,keyword,expected in (("슈퍼스타코인 강남 1호점","아르바이트","001",["a"]),
                                        ("전체 소속","정규직","박",["b"]),
                                        ("미지정","전체 직책","",["c"]),
                                        ("전체 소속","전체 직책","' OR 1=1 --",[])):
            month=self.cal.month(nav.criteria(wp,pos,keyword))
            self.assertEqual([v.employee.employee_id for v in month.employees],expected)
        self.assertEqual(self.query("SELECT * FROM work_schedules"),before)

    def test_canvas_renders_bands_and_shift_segments_without_recomputing_breaks(self):
        self.populate()
        widget=object.__new__(StaffingTimeline)
        widget.canvas=Mock()
        widget.canvas.winfo_width.return_value=850
        widget.canvas.winfo_height.return_value=242
        widget.info=Mock();widget.theme=MagicMock()
        widget._day=self.day()
        widget._draw()
        texts=[k.get("text") for _,k in widget.canvas.create_text.call_args_list]
        self.assertIn("00:00",texts)
        self.assertIn("24:00",texts)
        self.assertIn("추가 · 전일",texts)
        self.assertIn("대타",texts)
        self.assertTrue(any(k.get("stipple")=="gray25" for _,k in widget.canvas.create_rectangle.call_args_list))
        widget._day=None
        widget._draw()
        widget.canvas.delete.assert_called_with("all")


class Var:
    def __init__(self,val):self.val=val
    def get(self):return self.val
    def set(self,val):self.val=val


class CallbackTests(Fixture):
    def page(self):
        p=object.__new__(OverallScheduleCalendar)
        p._visible=True;p._snapshot=None;p._wide=True
        p.today=lambda:TODAY;p.nav=CalendarNavigation.at(TODAY)
        p.authorize=self.access.require_session;p.query_loader=Mock(side_effect=self.cal.month)
        p.year=Var("2027");p.month=Var("01");p.workplace=Var("전체 소속")
        p.position=Var("전체 직책");p.keyword=Var("");p.include_issues=Var(False)
        for field in ("prev","next","scroller","message","month_title","month_totals","day_title",
                      "day_summary","day_issues","table","timeline"):
            setattr(p,field,Mock())
        p.day_buttons=[Mock() for _ in range(42)]
        return p

    def test_month_navigation_and_selection_reuses_snapshot(self):
        p=self.page();self.populate()
        self.assertTrue(p.refresh())
        self.assertEqual(p.query_loader.call_count,1)
        i=next(i for i,c in enumerate(p._cells) if c.number==11)
        self.assertTrue(p._select_slot(i))
        self.assertEqual(p.query_loader.call_count,1)
        self.assertEqual(p.nav.day,11)
        p.include_issues.set(True);p._render_selected()
        self.assertIn("issue:a",dict(p.table.set_rows.call_args.args[0]))
        self.assertTrue(p.move(1))
        self.assertEqual((p.nav.year,p.nav.month,p.nav.day),(2027,2,11))
        self.assertTrue(p.go_today())
        self.assertEqual(p.nav.selected_date,TODAY)

    def test_filter_failure_and_edit_clear_old_snapshot(self):
        p=self.page();self.populate()
        self.assertTrue(p.refresh())
        p.keyword.set("김")
        p._criteria_changed()
        self.assertIsNone(p._snapshot)
        p.table.set_rows.assert_called_with(())
        p.timeline.clear.assert_called()
        self.assertTrue(p.go_month())
        self.assertEqual([v.employee.employee_id for v in p._snapshot.employees],["a"])
        p.query_loader.side_effect=CalendarQueryUnavailable("DB 조회 실패")
        self.assertFalse(p.refresh())
        self.assertIsNone(p._snapshot)
        p.table.set_rows.assert_called_with(())
        self.assertFalse(p._select_slot(5))

    def test_hide_and_session_expiry_clear_rows(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.on_hide()
        self.assertIsNone(p._snapshot)
        n=p.query_loader.call_count
        self.assertFalse(p.refresh())
        self.assertEqual(p.query_loader.call_count,n)
        p._visible=True
        self.assertTrue(p.refresh())
        self.access.auth.logout()
        self.assertFalse(p._render_selected())
        self.assertIsNone(p._snapshot)
        self.assertFalse(p.refresh())

    def test_invalid_month_does_not_query_and_go_today_recovers(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.year.set("xxxx")
        self.assertFalse(p.go_month())
        self.assertIsNone(p._snapshot)
        self.assertEqual(p.query_loader.call_count,1)
        self.assertTrue(p.go_today())
        self.assertEqual(p.year.get(),"2027")

    def test_tab_lifecycle_and_generation_cancellation(self):
        page=object.__new__(ScheduleWorkspacePage)
        page._visible=False;page._active_tab=None
        page.authorize=self.access.require_session
        page.calendar=Mock();page._generation_page=Mock()
        page.calendar_button=Mock();page.generation_button=Mock()
        page.on_show()
        page.calendar.on_show.assert_called_once()
        self.assertTrue(page.show_tab("generation"))
        page.calendar.on_hide.assert_called_once()
        page._generation_page.on_show.assert_called_once()
        self.assertTrue(page.show_tab("calendar"))
        page._generation_page.on_hide.assert_called_once()
        self.assertEqual(page.calendar.on_show.call_count,2)
        page.on_hide()
        self.assertIsNone(page._active_tab)
        self.assertFalse(page.show_tab("generation"))

    def test_application_routes_authenticated_loader(self):
        app=object.__new__(AdminApplication)
        app._calendar_service=self.cal
        app._require_access=self.access.require_session
        app._load_protected=lambda loader:loader()
        page=app.refresh_schedule_calendar(Q(2027,1))
        self.assertEqual(page.month,1)
        self.access.auth.logout()
        with self.assertRaises(SessionRequired):app.refresh_schedule_calendar(Q(2027,1))


@unittest.skipIf(tk is None,"Tkinter unavailable")
class RealGuiTests(Fixture):
    def setUp(self):
        super().setUp()
        try:self.root=tk.Tk()
        except tk.TclError:self.skipTest("No graphical display")
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(self.cleanup_root)
        self.root.geometry("1500x900")
        from app.gui.theme import Theme
        self.theme=Theme(self.root)

    def cleanup_root(self):
        self.root.destroy()
        self.assertEqual(self.errors,[])

    def make_page(self):
        p=OverallScheduleCalendar(self.root,self.theme,SPEC,lambda _:None,query_loader=self.cal.month,
                                  authorize=self.access.require_session,today=lambda:TODAY)
        p.pack(fill="both",expand=True)
        p.on_show();self.root.update()
        return p

    def test_real_widgets_and_responsive_layout(self):
        self.populate()
        p=self.make_page()
        self.assertTrue(p._wide)
        self.assertEqual(len(p.day_buttons),42)
        self.assertEqual(len(p.table.tree.get_children()),4)
        self.assertTrue(p.timeline.canvas.find_all())
        slot=next(i for i,c in enumerate(p._cells) if c.number==11)
        p.day_buttons[slot].invoke()
        self.assertEqual(p.nav.day,11)
        p.include_issues.set(True)
        p._render_selected()
        self.assertIn("issue:a",p.table.tree.get_children())
        self.root.geometry("920x600");self.root.update()
        self.assertFalse(p._wide)
        p.keyword.set("김")
        self.assertIsNone(p._snapshot)
        p.search_button.invoke()
        self.assertEqual([v.employee.employee_id for v in p._snapshot.employees],["a"])
        p.next.invoke()
        self.assertEqual(p.nav.month,2)
        p.today_button.invoke()
        self.assertEqual(p.nav.selected_date,TODAY)
        p.destroy()

    def test_real_tab_preserves_generation_and_refresh(self):
        p=ScheduleWorkspacePage(self.root,self.theme,SPEC,lambda _:None,
                                query_loader=self.cal.month,authorize=self.access.require_session,
                                operation=lambda method,*a,**kw:getattr(self.batch,method)(*a,**kw))
        p.pack(fill="both",expand=True);p.on_show()
        p.calendar.year.set("2027");p.calendar.month.set("01");p.calendar.go_month()
        self.assertEqual(p.calendar._snapshot.statistics.shift_count,0)
        self.assertTrue(p.show_tab("generation"))
        batch=p._generation_page
        batch.start.set("2027-01-01");batch.end.set("2027-01-31")
        self.assertTrue(batch.preview())
        # Stop the queued preview by leaving this tab, then regenerate normally.
        p.show_tab("calendar")
        self.assertIsNone(batch._phase)
        self.assertIsNone(batch._job)
        p.show_tab("generation")
        self.assertTrue(batch.preview())
        for _ in range(60):
            self.root.after(5);self.root.update()
            if not batch._phase:break
        self.assertFalse(batch._phase)
        with patch("app.gui.pages.schedules.confirm_save",return_value=True):
            self.assertTrue(batch.apply())
        for _ in range(60):
            self.root.after(5);self.root.update()
            if not batch._phase:break
        self.assertFalse(batch._phase)
        p.show_tab("calendar")
        self.assertEqual(p.calendar._snapshot.statistics.shift_count,4)
        p.on_close();p.destroy()
