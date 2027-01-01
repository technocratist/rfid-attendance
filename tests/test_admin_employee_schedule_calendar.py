"""STEP 22-B 2-B: individual read-only calendar, exact scope and entry points."""
from contextlib import closing
from dataclasses import replace
from datetime import date
from unittest.mock import Mock, patch
import unittest

from app.database.connection import get_connection
from app.gui.employee_calendar_policy import (
    personal_view, individual_cells, employee_heading, contract_text, selected_contract,
    personal_rows, day_note, month_summary, employee_for_row,
)
from app.gui.schedule_calendar_policy import CalendarNavigation
from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
from app.gui.pages.schedule_workspace import ScheduleWorkspacePage
from app.gui.pages.employees import EmployeesPage
from app.models.calendar_query import CalendarQueryCriteria as Q, CalendarDayStatus as S, CalendarQueryValidationError, CalendarQueryUnavailable
from app.models.work_schedule import WorkScheduleNotFound
from app.models.auth import SessionRequired
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.services.calendar_query_service import CalendarQueryService
from test_admin_overall_schedule_calendar import Fixture, Var, TODAY, SPEC
from test_admin_attendance_query import ts
from test_admin_login import tk


class ProjectionTests(Fixture):
    def get(self,ident="a",year=2027,month=1):
        return self.cal.month(Q(year,month,employee_id=ident))

    def test_identity_contract_and_no_contract(self):
        view=self.get()
        person=personal_view(view,"a",2027,1)
        self.assertIn("김민수 (001)",employee_heading(person.employee))
        self.assertIn("2027-01-31",contract_text(person.contracts[0]))
        self.assertIn("고정근무",selected_contract(person,person.days[3]))
        with self.assertRaises(CalendarQueryValidationError):personal_view(view,"b",2027,1)
        with self.assertRaises(CalendarQueryValidationError):personal_view(self.cal.month(Q(2027,1)),"a",2027,1)
        with self.assertRaises(CalendarQueryValidationError):personal_view(replace(view,days=view.days[:-1]),"a",2027,1)
        c=personal_view(self.get("c"),"c",2027,1)
        self.assertEqual(c.contracts,())
        self.assertTrue(all(d.status==S.OUTSIDE_CONTRACT for d in c.days))
        self.assertIn("적용 계약 없음",selected_contract(c,c.days[0]))

    def test_status_grid_and_expected_missing(self):
        p=self.get().employees[0]
        cells={c.number:c for c in individual_cells(CalendarNavigation.at(TODAY),p,TODAY) if c.number}
        self.assertEqual(len(cells),31)
        self.assertIn("미생성",cells[4].text)
        self.assertIn("09:00",cells[4].text)
        self.assertEqual(cells[4].tone,"warning")
        self.assertIn("정기 휴무",cells[5].text)
        self.assertEqual(cells[5].tone,"off")
        self.assertIn("미생성",day_note(p.days[3]))
        self.assertEqual(p.statistics.work_day_count,0)

    def test_effective_segments_substitution_and_carry(self):
        self.populate()
        a=self.get()
        p=a.employees[0]
        rows=dict(personal_rows(p.days[3],a.days[3]))
        self.assertEqual(rows["shift:normal"][1],"09:00~11:00")
        self.assertIn("부분 대체",rows["shift:normal"][0])
        self.assertEqual(rows["shift:normal"][4],"1:30")
        self.assertEqual(rows["shift:extra"][4],"2:00")
        self.assertEqual(p.statistics.work_day_count,1)
        self.assertEqual(p.statistics.net_seconds,12600)
        self.assertIn("순근무 3:30",month_summary(p.statistics))
        cell=next(c for c in individual_cells(CalendarNavigation.at(TODAY),p,TODAY) if c.number==4)
        self.assertIn("+1",cell.text)
        b=self.get("b")
        rows=dict(personal_rows(b.employees[0].days[3],b.days[3]))
        self.assertEqual(rows["shift:sub"][0],"대타")
        self.assertEqual(rows["carry:night"][1],"00:00~02:00")
        self.assertEqual(rows["carry:night"][4],"확인 필요")
        self.assertEqual(b.days[3].statistics.net_seconds,3600)
        self.assertEqual(b.statistics.net_seconds,16200)

    def test_cancelled_stays_visible_but_not_aggregated(self):
        self.shift("cancel","a","2027-01-04","09:00","15:00",kind="CONTRACTED")
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            r=WorkScheduleRepository(c)
            r.cancel("b","cancel",expected=r.get("b","cancel"))
            c.commit()
        a=self.get()
        p=a.employees[0]
        self.assertEqual(p.days[3].status,S.CANCELLED)
        rows=dict(personal_rows(p.days[3],a.days[3]))
        self.assertIn("취소",rows["shift:cancel"][-1])
        self.assertEqual(rows["shift:cancel"][4],"—")
        self.assertEqual(p.statistics.net_seconds,0)
        self.assertEqual(p.statistics.cancelled_shift_count,1)

    def test_cross_month_start_attribution(self):
        self.shift("month-end","b","2027-01-31","22:00","02:00",minutes=30)
        jan=self.get("b")
        feb=self.get("b",2027,2)
        self.assertEqual(jan.statistics.net_seconds,12600)
        self.assertEqual(feb.statistics.net_seconds,0)
        rows=dict(personal_rows(feb.employees[0].days[0],feb.days[0]))
        self.assertEqual(rows["carry:month-end"][1],"00:00~02:00")
        self.assertEqual(rows["carry:month-end"][5],"시작일 집계")
        cells=individual_cells(CalendarNavigation(2027,2,1),feb.employees[0],TODAY,carry_dates={"2027-02-01"})
        self.assertIn("전일 이월",next(c for c in cells if c.number==1).text)

    def test_full_substitute_and_designated_off(self):
        self.shift("original","a","2027-01-04","09:00","15:00",kind="CONTRACTED")
        self.shift("replacement","b","2027-01-04","09:00","15:00")
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            WorkScheduleRepository(c).link_substitution("b","all","original","replacement",reason="test",admin_id=self.owner.admin_id)
            c.commit()
        self.write("INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,attendance_status) VALUES('off','a','2027-01-11','OFF','PENDING')")
        a=self.get();p=a.employees[0]
        self.assertEqual(p.days[3].status,S.SUBSTITUTED)
        self.assertEqual(p.days[10].status,S.DESIGNATED_OFF)
        self.assertEqual(p.statistics.net_seconds,0)
        self.assertIn("대타 대체",dict(personal_rows(p.days[3],a.days[3]))["shift:original"][-1])
        cells={c.number:c for c in individual_cells(CalendarNavigation.at(TODAY),p,TODAY) if c.number}
        self.assertEqual(cells[4].tone,"cancelled")
        self.assertEqual(cells[11].tone,"off")
        self.assertIn("지정 휴무",cells[11].text)

    def test_exact_row_identity_even_same_name_and_issue(self):
        self.populate()
        self.write("UPDATE employees SET name='김민수',revision=revision+1 WHERE employee_id='b'")
        day=self.cal.month(Q(2027,1)).days[3]
        self.assertEqual(employee_for_row(day,"shift:normal"),"a")
        self.assertEqual(employee_for_row(day,"shift:night"),"b")
        self.assertEqual(employee_for_row(day,"shift:sub"),"b")
        self.assertIsNone(employee_for_row(day,"김민수"))
        self.assertEqual(employee_for_row(self.cal.month(Q(2027,1)).days[10],"issue:a"),"a")

    def test_branch_scope_read_only_and_general_admin(self):
        self.populate()
        before=self.query("SELECT * FROM work_schedules ORDER BY schedule_id")
        self.second_branch()
        for ident in ("foreign","unknown"):
            with self.assertRaises(WorkScheduleNotFound):self.get(ident)
        _,access,_=self.manager()
        view=CalendarQueryService(access).month(Q(2027,1,employee_id="a"))
        self.assertEqual(view.employees[0].employee.employee_id,"a")
        self.assertEqual(self.query("SELECT * FROM work_schedules ORDER BY schedule_id"),before)
        with self.assertRaises(WorkScheduleNotFound):
            CalendarQueryService(access).month(Q(2027,1,employee_id="foreign"))


class CallbackTests(Fixture):
    def page(self,ident="a"):
        p=object.__new__(EmployeeScheduleCalendar)
        p._visible=True;p._snapshot=None;p._person=None;p._wide=True
        p.employee_id=ident;p.nav=CalendarNavigation.at(TODAY);p.today=lambda:TODAY
        p.authorize=self.access.require_session;p.query_loader=Mock(side_effect=self.cal.month)
        p.year=Var("2027");p.month=Var("01")
        p.on_back=Mock(return_value=True)
        for k in ("prev","next","scroller","message","month_title","month_totals","day_title",
                  "day_summary","day_issues","table","timeline","contract_label","contract_history","identity"):
            setattr(p,k,Mock())
        p.day_buttons=[Mock() for _ in range(42)]
        return p

    def test_day_click_and_month_change_exact_id(self):
        p=self.page()
        self.assertTrue(p.refresh())
        self.assertEqual(p.query_loader.call_args.args,(Q(2027,1,employee_id="a"),))
        self.assertTrue(p._select_slot(next(i for i,c in enumerate(p._cells) if c.number==11)))
        self.assertEqual(p.query_loader.call_count,1)
        self.assertTrue(p.move(1))
        self.assertEqual(p.query_loader.call_args.args,(Q(2027,2,employee_id="a"),))
        self.assertTrue(p.go_today())
        self.assertTrue(p.back())
        p.on_back.assert_called_once()

    def test_failed_query_and_wrong_identity_clear_data(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.query_loader.side_effect=None
        p.query_loader.return_value=self.cal.month(Q(2027,1,employee_id="b"))
        self.assertFalse(p.refresh())
        self.assertIsNone(p._person)
        p.table.set_rows.assert_called_with(())
        p.contract_history.set_rows.assert_called_with(())
        p.identity.configure.assert_called_with(text="직원 상세 달력")
        p.query_loader.side_effect=CalendarQueryUnavailable("조회 실패")
        self.assertFalse(p.refresh())
        self.assertIsNone(p._snapshot)

    def test_hidden_and_expired_callbacks_clear_data(self):
        p=self.page()
        self.assertTrue(p.refresh())
        p.on_hide()
        self.assertFalse(p.refresh())
        self.assertFalse(p.back())
        p._visible=True
        self.assertTrue(p.refresh())
        self.access.auth.logout()
        self.assertFalse(p._render_selected())
        self.assertIsNone(p._snapshot)
        self.assertFalse(p.back())
        p.on_back.assert_not_called()

    def test_overall_selection_opener_uses_selected_date(self):
        self.populate()
        p=object.__new__(OverallScheduleCalendar)
        p._visible=True;p._snapshot=self.cal.month(Q(2027,1))
        p.nav=CalendarNavigation.at(TODAY);p.authorize=self.access.require_session
        p.table=Mock();p.open_employee=Mock(return_value=True)
        p.table.selected_ids.return_value=("shift:sub",)
        self.assertTrue(p.open_selected_employee())
        p.open_employee.assert_called_once_with("b",TODAY)
        p.table.selected_ids.return_value=("not-a-row",)
        self.assertFalse(p.open_selected_employee())
        p._visible=False
        self.assertFalse(p.open_selected_employee())

    def test_workspace_open_and_return_keeps_month_filters(self):
        w=object.__new__(ScheduleWorkspacePage)
        w._visible=True;w._active_tab="calendar";w._employee_page=None
        w.authorize=self.access.require_session;w.query_loader=self.cal.month
        w.calendar=Mock();w.calendar.nav.selected_date=TODAY
        w.calendar._selected_employee_id.return_value="a"
        w.calendar_button=Mock();w.generation_button=Mock()
        w.body=Mock();w.theme=Mock();w.spec=SPEC;w.navigate=Mock()
        with patch("app.gui.pages.schedule_workspace.EmployeeScheduleCalendar") as ctor:
            self.assertFalse(w.open_employee("b",TODAY))
            ctor.assert_not_called()
            self.assertTrue(w.open_employee("a",TODAY))
            self.assertEqual(ctor.call_args.kwargs["initial_date"],TODAY)
            self.assertEqual(w._active_tab,"employee")
            self.assertTrue(w.show_tab("calendar"))
            ctor.return_value.destroy.assert_called_once()
            w.calendar.on_show.assert_called_once()
            self.assertIsNone(w._employee_page)

    def roster(self):
        p=object.__new__(EmployeesPage)
        p._visible=True;p.operation=Mock();p._branch=("BR","Branch")
        p.terms_view=None;p.form=None;p._delete_pending=None;p.card_dialog=None;p.audit_view=None
        p.calendar_loader=self.cal.month;p.calendar_view=None;p._calendar_origin=None
        p._rows={"a":Mock()};p.table=Mock();p.table.selected_ids.return_value=("a",)
        p.authorize=self.access.require_session;p.theme=Mock();p.spec=SPEC;p.navigate=Mock()
        p.list_panel=Mock();p._buttons=Mock();p._load=Mock(return_value=True)
        p._filters=("김",None);p._offset=25;p._criteria={"workplace":"SS_GN1"}
        return p

    def test_roster_returns_exact_filters_page_and_selection(self):
        p=self.roster()
        with patch("app.gui.pages.employee_schedule_calendar.EmployeeScheduleCalendar") as ctor:
            ctor.return_value.employee_id="a"
            self.assertTrue(p.open_selected_calendar())
            self.assertEqual(ctor.call_args.kwargs["employee_id"],"a")
            self.assertFalse(p.open_selected_calendar())
            self.assertTrue(p._return_from_calendar())
            p._load.assert_called_once_with("김",None,25,workplace="SS_GN1")
            p.table.tree.selection_set.assert_called_once_with("a")
            self.assertIsNone(p.calendar_view)
            ctor.return_value.destroy.assert_called_once()

    def test_detail_return_keeps_selected_contract(self):
        p=self.roster();p.terms_view=Mock();p.terms_view.detail_mode=True
        p.terms_view.employee_id="a";p.terms_view._overview=Mock();p.terms_view.form=None
        p.terms_view.table.selected_ids.return_value=("term",)
        p.terms_view._offset=25
        with patch("app.gui.pages.employee_schedule_calendar.EmployeeScheduleCalendar") as ctor:
            self.assertTrue(p._open_detail_calendar())
            self.assertTrue(p._return_from_calendar())
            p.terms_view._load.assert_called_once_with(25,selected="term")
            p._load.assert_not_called()
            ctor.return_value.destroy.assert_called_once()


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

    def test_real_workspace_opens_person_and_restores_day(self):
        self.populate()
        w=ScheduleWorkspacePage(self.root,self.theme,SPEC,lambda _:None,
                operation=Mock(),query_loader=self.cal.month,authorize=self.access.require_session)
        w.pack(fill="both",expand=True);w.on_show()
        w.calendar.nav.today(TODAY);w.calendar._set_month_controls();w.calendar.refresh()
        w.calendar.table.tree.selection_set("shift:sub")
        self.root.update()
        self.assertTrue(w.calendar.open_selected_employee())
        p=w._employee_page
        self.assertEqual(p.employee_id,"b")
        self.assertEqual(p.nav.selected_date,TODAY)
        self.assertIn("carry:night",p.table.tree.get_children())
        self.root.update()
        p.back_button.invoke()
        self.assertIsNone(w._employee_page)
        self.assertEqual(w.calendar.nav.selected_date,TODAY)
        self.assertEqual(w._active_tab,"calendar")
        w.destroy()

    def test_real_app_roster_and_detail_routes(self):
        from app.gui.application import AdminApplication
        from app.gui.context import AdminContext,AdminSettings
        app=AdminApplication(self.root,authorize=self.access.require_session,on_logout=Mock(),
                 on_change_password=Mock(),context=AdminContext(AdminSettings(self.db,"BR"),self.access.auth),
                 initial="employees")
        p=app.pages["employees"]
        p.keyword.set("김");p.refresh()
        p.table.tree.selection_set("a")
        self.root.update()
        self.assertTrue(p.open_selected_calendar())
        self.assertEqual(p.calendar_view.employee_id,"a")
        p.calendar_view.back_button.invoke()
        self.assertIsNone(p.calendar_view)
        self.assertEqual(p.keyword.get(),"김")
        self.assertEqual(p.table.selected_ids(),("a",))
        self.assertTrue(p.open_detail())
        p.terms_view.employee_calendar_button.invoke()
        self.assertEqual(p.calendar_view.employee_id,"a")
        p.calendar_view.back_button.invoke()
        self.assertIsNotNone(p.terms_view)
        self.assertIsNone(p.calendar_view)
        app.show_page("home")
        self.assertIsNone(p.calendar_view)
        app.destroy()
