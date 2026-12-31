"""STEP 21 PART 2: period logic, headless controller and real Tk acceptance."""
from datetime import date, timedelta
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from app.gui.attendance_table import (
    COLUMNS, SORTABLE, COLORS, PERIOD_LABELS, PAGE_SIZE, MIN_DATE, MAX_DATE,
    period_bounds, shift_period, choose_anchor, criteria_from_fields, sorted_criteria,
    page_criteria, fetch_page, page_text, row_values, summary_values,
)
from app.gui.pages.attendance import AttendancePage
from app.gui.application import AdminApplication
from app.models.attendance_query import AttendanceQueryCriteria as Q, AttendanceStatus as S, AttendanceQueryValidationError, AttendanceQueryUnavailable
from app.models.auth import SessionRequired
from app.models.employee import WORKPLACES
from app.services.attendance_query_policy import RECORD_SORTS
from test_admin_attendance_query import QueryFixture, DAY, AS_OF
from test_admin_login import PASSWORD, NEW_PASSWORD

try:
    import tkinter as tk
except ImportError:
    tk = None

TODAY = date(2026,12,25)  # Friday


class PeriodTests(TestCase):
    def test_daily_and_weekly_bounds_current_week(self):
        day=period_bounds("day",TODAY,TODAY)
        self.assertEqual((day.start,day.end),(TODAY,TODAY))
        week=period_bounds("week",TODAY,TODAY)
        self.assertEqual((week.start,week.end),(date(2026,12,21),TODAY))
        prior=shift_period(week,-1,TODAY)
        self.assertEqual((prior.start,prior.end),(date(2026,12,14),date(2026,12,20)))
        self.assertEqual(shift_period(prior,1,TODAY).end,TODAY)
        self.assertIsNone(shift_period(week,1,TODAY))

    def test_month_boundary_leap_year_year_rollover_and_today_clamp(self):
        now=date(2028,3,4)
        current=period_bounds("month",now,now)
        self.assertEqual((current.start,current.end),(date(2028,3,1),now))
        feb=shift_period(current,-1,now)
        self.assertEqual((feb.start,feb.end),(date(2028,2,1),date(2028,2,29)))
        jan=shift_period(feb,-1,now)
        dec=shift_period(jan,-1,now)
        self.assertEqual((dec.start,dec.end),(date(2027,12,1),date(2027,12,31)))
        self.assertIsNone(shift_period(current,1,now))

    def test_min_date_partial_week_and_max_date(self):
        for mode in ("day","week","month"):
            first=period_bounds(mode,MIN_DATE,TODAY)
            self.assertEqual(first.start,MIN_DATE)
            self.assertIsNone(shift_period(first,-1,TODAY))
            second=shift_period(first,1,TODAY)
            self.assertEqual(shift_period(second,-1,TODAY).start,MIN_DATE)
            last=period_bounds(mode,MAX_DATE,MAX_DATE)
            self.assertEqual(last.end,MAX_DATE)
            self.assertIsNone(shift_period(last,1,MAX_DATE))
        with self.assertRaises(ValueError): shift_period(first,2,TODAY)

    def test_period_anchor_and_backward_clock(self):
        self.assertEqual(choose_anchor("2026-12-01",TODAY),date(2026,12,1))
        for value in ("",None,"invalid","2030-01-01","1969-12-31"):
            self.assertEqual(choose_anchor(value,TODAY),TODAY)
        original=period_bounds("day",TODAY,TODAY)
        yesterday=TODAY-timedelta(days=1)
        self.assertEqual(period_bounds("day",original.anchor,yesterday).end,yesterday)
        self.assertEqual(period_bounds("week",TODAY,TODAY+timedelta(days=1)).end,TODAY+timedelta(days=1))

    def test_custom_open_bounds_validation_and_filter_mapping(self):
        def make(**changes):
            args=dict(name=" 김 ",code="10",workplace=WORKPLACES["SS_GN1"],
                      status="검토 필요",start="",end="",today=TODAY)
            return criteria_from_fields(**(args|changes))
        result=make()
        self.assertEqual((result.employee_name,result.employee_code,result.workplace_code,result.status),
                         ("김","10","SS_GN1",S.REVIEW))
        self.assertIsNone(result.start_date);self.assertIsNone(result.end_date)
        self.assertEqual(make(start="2026-12-01").start_date,"2026-12-01")
        self.assertEqual(make(end="2026-12-01",workplace="미지정",status="전체").workplace_code,"")
        for changes in (dict(start="2026-12-26"),dict(end="2026-12-26"),
                        dict(start="2026-12-25",end="2026-12-01"),
                        dict(start="2026-02-30"),dict(name="a\n"),dict(workplace="fake"),dict(status="fake")):
            with self.subTest(changes=changes),self.assertRaises(AttendanceQueryValidationError):
                make(**changes)

    def test_stable_sort_and_page_policy(self):
        self.assertEqual(set(RECORD_SORTS),SORTABLE)
        self.assertEqual(set(COLORS),set(S))
        q=Q(offset=200,limit=100,employee_name="김",status=S.OPEN)
        asc=sorted_criteria(q,"worked_seconds")
        self.assertEqual((asc.sort_by,asc.descending,asc.offset),("worked_seconds",False,0))
        self.assertEqual((asc.employee_name,asc.status),("김",S.OPEN))
        self.assertTrue(sorted_criteria(asc,"worked_seconds").descending)
        self.assertIsNone(page_criteria(q,250,1))
        self.assertEqual(page_criteria(q,250,-1).offset,100)
        self.assertIsNone(page_criteria(asc,250,-1))
        with self.assertRaises(ValueError): sorted_criteria(q,"reason")


class PresentationDataTests(QueryFixture):
    def test_overnight_row_exact_seconds_and_summary_from_db(self):
        self.employee("e","야간 직원","001")
        self.record("r","e",DAY+22*3600,DAY+26*3600+1)
        self.add_break("b1","r",1800,DAY+24*3600)
        self.add_break("b2","r",900)
        page=self.service.search(Q(start_date=TODAY.isoformat(),end_date=TODAY.isoformat()))
        cells=dict(zip((col.key for col in COLUMNS),row_values(page.items[0])))
        self.assertEqual((cells["check_in_at"],cells["check_out_at"]),("22:00:00","익일 02:00:01"))
        self.assertEqual((cells["gross_seconds"],cells["break_seconds"],cells["worked_seconds"]),
                         ("4:00:01","0:45:00","3:15:01"))
        values=summary_values(page.statistics)
        self.assertEqual((values["employees"],values["days"],values["completed"],values["worked"]),
                         ("1명","1일","1건","3:15:01"))
        self.assertEqual(page_text(page),"전체 1건 · 1~1건 표시")

    def test_review_void_open_display_without_inventing_worked_hours(self):
        for e in "abcd": self.employee(e)
        self.record("open","a",AS_OF-10)
        self.record("long","b",AS_OF-57601)
        self.record("review","c",DAY,DAY+3600,status="REVIEW",reason="비공개 사유")
        self.record("void","d",DAY,DAY+3600,status="VOID",reason="비공개 사유")
        page=self.service.search()
        rows={r.record_id:dict(zip((col.key for col in COLUMNS),row_values(r))) for r in page.items}
        self.assertEqual(rows["open"]["worked_seconds"],"—")
        self.assertEqual(rows["long"]["status"],"장시간 미퇴근")
        self.assertEqual(rows["review"]["reason"],"기존 검토 대상")
        self.assertEqual(rows["void"]["status"],"무효")
        self.assertNotIn("비공개",repr(rows))
        summary=summary_values(page.statistics)
        self.assertEqual(summary["worked"],"0:00:00")
        self.assertEqual(summary["statuses"],"미퇴근 1  ·  장시간 1  ·  검토 1  ·  무효 1")

    def test_filter_global_order_and_summary_before_pagination(self):
        for i,hours in ((1,10),(2,9),(3,4),(4,5)):
            ident=f"e{i}"
            self.employee(ident,"김직원",f"10{i}","SS_GN1" if i<4 else "BT_GN1")
            self.record(f"r{i}",ident,DAY,DAY+hours*3600)
        self.second_branch()
        q=criteria_from_fields(name="김",code="10",workplace=WORKPLACES["SS_GN1"],
             status="출퇴근 완료",start=TODAY.isoformat(),end=TODAY.isoformat(),
             today=TODAY,limit=2)
        q=sorted_criteria(q,"worked_seconds")
        q,page=fetch_page(self.service.search,q)
        self.assertEqual([r.record_id for r in page.items],["r3","r2"])
        self.assertEqual(page.total,3)
        self.assertEqual(summary_values(page.statistics)["worked"],"23:00:00")
        q2,page2=fetch_page(self.service.search,page_criteria(q,page.total,1))
        self.assertEqual([r.record_id for r in page2.items],["r1"])
        self.assertEqual(page2.statistics,page.statistics)
        self.assertEqual(page_text(page2),"전체 3건 · 3~3건 표시")
        self.assertEqual(q2.offset,2)

    def test_fetch_page_rebases_stale_offset_with_real_db(self):
        self.employee("a")
        self.record("r","a",DAY,DAY+3600)
        q,p=fetch_page(self.service.search,Q(offset=100,limit=PAGE_SIZE))
        self.assertEqual((q.offset,p.offset,p.total),(0,0,1))
        q,p=fetch_page(self.service.search,Q(offset=100,limit=PAGE_SIZE,keyword="absent"))
        self.assertEqual((q.offset,p.offset,p.total),(0,0,0))
        self.assertEqual(page_text(p),"조회 결과 0건")


def var(value):
    holder=[value]
    obj=Mock()
    obj.get.side_effect=lambda:holder[0]
    obj.set.side_effect=lambda value:holder.__setitem__(0,value)
    return obj


def stub_page(loader, *, today=lambda:TODAY, authorize=lambda:None):
    """Real page methods with widget doubles; no dependency on DISPLAY."""
    p=object.__new__(AttendancePage)
    p.query_loader=loader
    p.authorize=authorize
    p.today=today
    p._visible=True
    p._syncing=False
    p._dirty=True
    p._rows={}
    p._query=Q(limit=PAGE_SIZE)
    p._page=None
    p._period=period_bounds("day",today(),today())
    for key,value in dict(name="",code="",workplace="전체",status="전체",mode="일별",
                          start=p._period.start_text,end=p._period.end_text).items():
        setattr(p,key,var(value))
    for attr in ("table","period_prev","period_next","prev_button","next_button",
                 "start_picker","end_picker","name_entry","code_entry","workplace_box",
                 "status_box","totals_label","status_totals","confirmed_totals","page_label","result_label"):
        setattr(p,attr,Mock())
    p.metrics={key:Mock() for key in ("employees","days","completed","worked")}
    # No callbacks in variable doubles; tests explicitly trigger trace handlers.
    return p


class HeadlessPageTests(QueryFixture):
    def setUp(self):
        super().setUp()
        self.employee("a","김민수","001")
        self.employee("b","박","002","BT_GN1")
        self.record("a1","a",DAY+8*3600,DAY+17*3600)
        self.record("b1","b",DAY+8*3600,DAY+18*3600)
        self.record("a2","a",DAY-86400+8*3600,DAY-86400+16*3600)
        self.second_branch()
        self.loader=Mock(side_effect=self.service.search)
        self.p=stub_page(self.loader,authorize=self.access.require_session)

    def test_default_day_and_complex_search_then_reset(self):
        p=self.p
        self.assertTrue(p.refresh())
        self.assertEqual(set(p._rows),{"a1","b1"})
        self.assertEqual(self.loader.call_args.args[0].start_date,TODAY.isoformat())
        p.name.set("김");p.code.set("00");p.workplace.set(WORKPLACES["SS_GN1"])
        p.status.set("출퇴근 완료")
        p._filter_changed()
        self.assertFalse(p._rows)
        self.assertFalse(p.sort_by("worked_seconds"))
        self.assertTrue(p.refresh())
        self.assertEqual(set(p._rows),{"a1"})
        self.assertEqual(p._page.total,1)
        self.assertTrue(p.reset())
        self.assertEqual(set(p._rows),{"a1","b1"})
        self.assertEqual((p.name.get(),p.code.get(),p.workplace.get(),p.status.get()),("","","전체","전체"))

    def test_presets_navigation_direct_and_all(self):
        p=self.p
        p.mode.set("주별")
        self.assertTrue(p.change_mode())
        self.assertEqual((p.start.get(),p.end.get()),("2026-12-21","2026-12-25"))
        self.assertEqual(p._page.total,3)
        self.assertFalse(p.move_period(1))
        self.assertTrue(p.move_period(-1));self.assertEqual(p._page.total,0)
        self.assertTrue(p.move_period(1));self.assertEqual(p._page.total,3)
        p.mode.set("월별");self.assertTrue(p.change_mode())
        self.assertEqual(p.start.get(),"2026-12-01")
        p.start.set("2026-12-24");p.end.set("2026-12-24");p._date_changed()
        self.assertEqual(p.mode.get(),"직접 지정");self.assertIsNone(p._period)
        self.assertFalse(p.move_period(1))
        self.assertTrue(p.refresh());self.assertEqual(set(p._rows),{"a2"})
        p.mode.set("전체 기간");self.assertTrue(p.change_mode())
        self.assertEqual((p.start.get(),p.end.get()),("",""))
        self.assertEqual(p._page.total,3)
        self.assertTrue(p.go_today());self.assertEqual(p._page.total,2)

    def test_sort_global_and_pagination_updates_aggregate_no_stale(self):
        p=self.p
        with patch("app.gui.pages.attendance.PAGE_SIZE",1):
            self.assertTrue(p.refresh())
        self.assertEqual(p._page.total,2)
        p.metrics["worked"].configure.assert_called_with(text="19:00:00")
        self.assertTrue(p.sort_by("worked_seconds"))
        self.assertEqual(list(p._rows),["a1"])
        self.assertTrue(p.turn_page(1))
        self.assertEqual(list(p._rows),["b1"])
        p.metrics["worked"].configure.assert_called_with(text="19:00:00")
        self.assertFalse(p.turn_page(1))
        self.assertTrue(p.sort_by("worked_seconds"))
        self.assertEqual((p._query.offset,list(p._rows)),(0,["b1"]))
        self.assertFalse(p.turn_page(-1))
        self.assertFalse(p.sort_by("reason"))

    def test_status_filter_distinguishes_open_overdue_review_and_void(self):
        self.as_of=DAY+23*3600
        for ident in ("open","late","review","void"):
            self.employee(ident)
        self.record("open","open",DAY+20*3600)
        self.record("late","late",DAY+6*3600)
        self.record("review","review",DAY+9*3600,DAY+10*3600,status="REVIEW",reason="사유")
        self.record("void","void",DAY+9*3600,DAY+10*3600,status="VOID",reason="사유")
        p=self.p
        for text,ident,state in (
            ("미퇴근","open",S.OPEN),("장시간 미퇴근","late",S.LONG_OPEN),
            ("검토 필요","review",S.REVIEW),("무효","void",S.VOID),
        ):
            p.status.set(text)
            p._filter_changed()
            self.assertTrue(p.refresh())
            self.assertEqual(set(p._rows),{ident})
            p.table.tree.item.assert_called_with(ident,tags=(str(state),))
            p.metrics["worked"].configure.assert_called_with(text="0:00:00")
        p.status.set("전체");p._filter_changed()
        self.assertTrue(p.refresh())
        self.assertEqual(p._page.total,6)
        p.metrics["worked"].configure.assert_called_with(text="19:00:00")

    def test_invalid_date_and_query_error_clear_data(self):
        p=self.p;self.assertTrue(p.refresh())
        p.start.set("2026-12-25");p.end.set("2026-12-24");p._date_changed()
        count=self.loader.call_count
        self.assertFalse(p.refresh())
        self.assertEqual(self.loader.call_count,count)
        self.assertFalse(p._rows);self.assertIsNone(p._page)
        p.end_picker.field.state.assert_called_with(["invalid"])
        p.metrics["worked"].configure.assert_called_with(text="—")
        self.assertTrue(p.go_today())
        self.loader.side_effect=AttendanceQueryUnavailable("DB 조회 실패")
        self.assertFalse(p.refresh());self.assertFalse(p._rows)
        p.result_label.configure.assert_called_with(text="DB 조회 실패",fg="#B4232B")
        self.assertFalse(p.turn_page(1))

    def test_hide_clears_cached_rows_and_calendar_and_close_clears_search(self):
        p=self.p;p.name.set("김")
        self.assertTrue(p.refresh())
        p.on_hide()
        p.start_picker.close.assert_called()
        p.end_picker.close.assert_called()
        self.assertIsNone(p._page);self.assertFalse(p._rows)
        self.assertFalse(p.refresh())
        p.on_show()
        self.assertEqual(set(p._rows),{"a1"})
        p.on_close()
        self.assertFalse(p._rows)
        self.assertEqual(p.name.get(),"")
        self.assertFalse(p.sort_by("work_date"))

    def test_expired_session_clears_rows_and_blocks_calendar(self):
        p=self.p
        self.assertTrue(p.refresh())
        self.elapsed+=11
        self.assertFalse(p._open_calendar(p.start_picker))
        self.assertFalse(p._rows)
        self.assertIsNone(p._page)
        self.assertFalse(p.refresh())
        p.metrics["worked"].configure.assert_called_with(text="—")

    def test_session_bound_application_gate(self):
        app=object.__new__(AdminApplication)
        app._attendance_query_service=self.service
        app._closed=False;app._access_failed=False
        app.session=self.access.session;app.authorize=self.access.require_session
        app._deny_access=Mock()
        result=app.refresh_attendance(Q())
        self.assertEqual(result.total,3)
        self.elapsed+=11
        with self.assertRaises(SessionRequired): app.refresh_attendance(Q())
        app._deny_access.assert_called()

    def test_read_only_database_and_general_admin(self):
        member,access,service=self.manager()
        p=stub_page(service.search,authorize=access.require_session)
        before=self.query("SELECT * FROM attendance_records ORDER BY record_id")
        events=self.query("SELECT * FROM attendance_events")
        self.assertTrue(p.refresh())
        self.assertEqual(set(p._rows),{"a1","b1"})
        self.assertEqual(before,self.query("SELECT * FROM attendance_records ORDER BY record_id"))
        self.assertEqual(events,self.query("SELECT * FROM attendance_events"))
        self.assertEqual(self.query("PRAGMA user_version"),[(8,)])
        self.access.set_admin_active(member.admin_id,is_active=False)
        self.assertFalse(p.refresh())
        self.assertFalse(p._rows)


@skipIf(tk is None,"Tkinter unavailable")
class RealAttendanceGuiTests(QueryFixture):
    """Full authenticated Tk shell, widgets and real v8 DB. Desktop required."""
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: "+str(exc))
        super().setUp()
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.addCleanup(lambda:self.assertFalse(self.errors))
        self.addCleanup(self.cleanup_root)
        self.employee("a","김민수","001")
        self.employee("b","박","002","BT_GN1")
        self.record("a1","a",DAY+22*3600,DAY+26*3600)
        self.record("b1","b",DAY+9*3600,DAY+18*3600)
        self.record("a2","a",DAY-86400+8*3600,DAY-86400+16*3600)
        self.second_branch()
        self.access.register_additional_admin("manager","Manager",NEW_PASSWORD,NEW_PASSWORD)
        member=self.access.list_admin_accounts()
        manager=next(row for row in member if row.username=="manager")
        self.access.set_admin_active(manager.admin_id,is_active=True)
        self.auth=self.access.auth
        self.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext,AdminSettings
        self.controller=AuthController(self.root,self.auth,initial="attendance",
            context=AdminContext(AdminSettings(self.db,"BR"),self.auth))
        clock=patch("app.services.attendance_query_service.capture_clock",return_value=(AS_OF,0))
        clock.start();self.addCleanup(clock.stop)

    def cleanup_root(self):
        try:
            if self.root.winfo_exists():
                if hasattr(self,"controller"):
                    self.controller.close()
                else:
                    self.root.destroy()
        except tk.TclError:
            pass

    def login(self,username="owner",password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username,password))
        self.root.update()
        p=self.controller.app.pages["attendance"]
        p.today=lambda:TODAY
        for picker in (p.start_picker,p.end_picker):
            picker.today=p.today;picker.max_date=p.today
        p.go_today()
        self.root.update()
        return p

    def test_real_table_columns_scroll_resize_sort_and_filter(self):
        p=self.login()
        self.assertEqual(set(p.table.tree.get_children()),{"a1","b1"})
        self.assertEqual(p.table.tree.set("a1","check_out_at"),"익일 02:00:00")
        self.assertEqual(p.table.tree.item("a1","tags"),("COMPLETED",))
        self.assertEqual(p.metrics["worked"].cget("text"),"13:00:00")
        self.assertTrue(p.sort_by("worked_seconds"))
        self.assertEqual(p.table.tree.get_children(),("a1","b1"))
        self.assertIn("▲",p.table.tree.heading("worked_seconds","text"))
        p.name.set("김");p.code.set("001")
        p.workplace.set(WORKPLACES["SS_GN1"])
        self.assertTrue(p.refresh())
        self.assertEqual(p.table.tree.get_children(),("a1",))
        self.assertTrue(p.table.vscroll.winfo_ismapped())
        self.assertTrue(p.table.hscroll.winfo_ismapped())
        width=p.table.tree.column("employee_name","width")
        p.table.tree.column("employee_name",width=width+20)
        self.assertEqual(p.table.tree.column("employee_name","width"),width+20)
        self.root.geometry("1180x700");self.root.update()
        self.assertTrue(p.table.winfo_ismapped())
        self.assertGreater(p.table.winfo_height(),25)
        self.assertLessEqual(p.table.winfo_rooty()+p.table.winfo_height(),
                             p.winfo_rooty()+p.winfo_height()+1)

    def test_real_calendar_future_disabled_period_and_navigation_cache(self):
        p=self.login()
        popup=p.start_picker.open()
        self.root.update()
        self.assertEqual(popup.day_buttons[date(2026,12,26)].cget("state"),"disabled")
        self.assertFalse(popup.choose(date(2026,12,26)))
        self.assertTrue(popup.choose(date(2026,12,24)))
        self.assertEqual(p.mode.get(),"직접 지정")
        self.assertIsNone(p.start_picker.popup)
        self.assertTrue(p.refresh())
        self.assertEqual(len(p.table.tree.get_children()),3)
        p.mode.set("주별"); self.assertTrue(p.change_mode())
        self.assertTrue(p.move_period(-1));self.assertEqual(len(p.table.tree.get_children()),0)
        self.assertTrue(p.move_period(1));self.assertEqual(len(p.table.tree.get_children()),3)
        popup=p.end_picker.open();self.assertIsNotNone(popup)
        app=self.controller.app
        self.assertTrue(app.show_page("home"))
        self.assertIsNone(p.end_picker.popup)
        self.assertEqual(p.table.tree.get_children(),())
        self.assertTrue(app.show_page("attendance"))
        self.assertIs(app.pages["attendance"],p)
        self.assertEqual(len(p.table.tree.get_children()),3)

    def test_real_general_admin_logout_and_revocation(self):
        p=self.login("manager",NEW_PASSWORD)
        self.assertEqual(p._page.total,2)
        self.elapsed+=11
        self.assertFalse(p.refresh())
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(p._rows)
        self.assertEqual(p.name.get() if p.winfo_exists() else "","")


if __name__=="__main__":
    import unittest
    unittest.main()
