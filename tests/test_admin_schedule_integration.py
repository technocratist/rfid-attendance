"""STEP 22-D. Cross-service acceptance on isolated v10 SQLite databases."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from unittest.mock import patch

from app.gui.comparison_policy import day_rows, roster_values
from app.models.attendance_query import AttendanceQueryCriteria
from app.models.calendar_query import CalendarQueryCriteria as Q
from app.models.schedule_comparison import ScheduleMatchType as M, ScheduleReviewFlag as F
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery, SCHEDULE_GROUP
from app.services.calendar_query_service import CalendarQueryService
from app.services.employment_term_service import EmploymentTermService
from app.services.schedule_generation_service import ScheduleGenerationService
from app.services.substitution_service import SubstitutionService
from app.services.schedule_comparison_service import ScheduleComparisonService, MonthlySubstitutionService
from test_admin_attendance_query import QueryFixture, ts
from test_admin_schedule_sync import DATA, CHANGED, FRIDAY, TODAY
from test_admin_substitution_gui import Setup, B, C

NOW = ts("2027-03-01 00:00")
START = ts("2027-01-04 09:00")


class WorkflowTests(QueryFixture):
    VERSION = 10

    def setUp(self):
        super().setUp()
        for name, value in (("today_kst", TODAY), ("capture_clock", (ts("2027-01-01 12:00"),100))):
            clock = patch("app.services.schedule_sync_policy." + name, return_value=value)
            clock.start()
            self.addCleanup(clock.stop)
        for person in "abc":
            self.employee(person)
        self.assign("b", self.owner.admin_id)
        self.compare = ScheduleComparisonService(self.access, now=lambda: NOW)

    def snapshot(self):
        return {name: self.query(f'SELECT * FROM "{name}" ORDER BY rowid')
                for name, in self.query("""SELECT name FROM sqlite_master WHERE type='table'
                    AND name NOT LIKE 'sqlite_%'""")}

    def test_contract_change_replacement_rfid_calendar_roster_and_audit(self):
        contracts = EmploymentTermService(self.access)
        term = contracts.register("a", DATA)
        for worker in "bc":
            contracts.register(worker, FRIDAY)
        gen = ScheduleGenerationService(self.access)
        bounds = ("a","2027-01-01","2027-01-31")
        preview = gen.preview(*bounds)
        self.assertEqual(preview.counts["KEEP"],9)
        self.assertEqual(gen.apply(*bounds, expected=preview).created_ids, ())
        change = replace(CHANGED, effective_from="2027-01-18")
        plan = contracts.preview_change(term.term_id, change, expected=term)
        contracts.change(term.term_id, change, expected=term, expected_preview=plan)
        days = dict(self.query("""SELECT work_date,schedule_id FROM work_schedules
            WHERE employee_id='a' AND status='PLANNED'"""))
        self.assertIn("2027-01-19",days)
        self.assertNotIn("2027-01-18",days)
        sub = SubstitutionService(self.access)
        state = sub.register(sub.load(days["2027-01-04"]), C)
        state = sub.modify(state, state.active[0].substitution_id,
                           replace(C,start="10:00",end="15:00"),reason="구간 변경")
        old = state.active[0].substitution_id
        state = sub.replace(state, old, replace(B,pause="12:00",resume="13:00"), reason="교체 요청")
        new = state.active[0].substitution_id
        other = sub.register(sub.load(days["2027-01-11"]), C)
        sub.cancel(other,other.active[0].substitution_id,reason="원래 일정 유지")
        self.assertEqual(self.tag(START,100,"CHECK_IN").outcome,"CHECK_IN")
        self.assertEqual(self.tag(START+21600,21700,"CHECK_OUT").outcome,"CHECK_OUT")
        rid = self.query("SELECT record_id FROM attendance_records")[0][0]
        self.add_break("rest",rid,3600,START+10800)
        before = self.snapshot()
        self.assertEqual(len(before["attendance_events"]),2)
        self.assertTrue({"work_day_status","weekly_allowances","payroll","payroll_items"} <= before.keys())
        cal = CalendarQueryService(self.access)
        q = Q(2027,1,employee_id="b")
        overall = cal.month(Q(2027,1))
        personal = cal.month(q)
        self.assertEqual(overall.days[3].statistics.employee_count,1)
        self.assertEqual(overall.days[10].statistics.normal_employee_count,1)
        self.assertEqual(overall.statistics.substitute_net_seconds,18000)
        self.assertEqual(personal.statistics.substitute_net_seconds,18000)
        view = self.compare.month(q)
        (row, values), = day_rows(view,date(2027,1,4))
        self.assertIn("대타",str(values))
        self.assertEqual(row.records[0].record_id,rid)
        self.assertEqual(row.flags,{F.MATCHED})
        stats, = MonthlySubstitutionService(self.access,now=lambda:NOW).month(q)
        self.assertEqual((stats,),view.statistics)
        self.assertEqual((stats.count,stats.days,stats.actual_seconds),(1,1,18000))
        self.assertIn("5:00",tuple(roster_values(stats)))
        actual, = self.service.search(AttendanceQueryCriteria(employee_id="b")).items
        self.assertEqual(actual.worked_seconds,stats.actual_seconds)
        audit = AdminAuditQueryService(self.access)
        logs = audit.load(AuditQuery(category=SCHEDULE_GROUP,action="SUBSTITUTION_REPLACE"))
        self.assertIn(old,str(logs))
        self.assertIn(new,str(logs))
        self.assertNotIn(B.detail,str(logs))
        self.assertEqual(before,self.snapshot())
        self.integrity()

    def test_uncommitted_scan_is_invisible_and_rollback_leaves_no_half_record(self):
        from app.services.attendance_service import AttendanceService
        process = AttendanceService._process
        query = Q(2027,1,employee_id="b")
        snapshots = []

        def before_commit(writer, scan, **kwargs):
            result = process(writer, scan, **kwargs)
            self.assertTrue(writer.conn.in_transaction)
            self.assertEqual(result.outcome,"CHECK_IN")
            snapshots.append(self.compare.month(query).rows)
            raise RuntimeError("simulated interruption")

        with patch.object(AttendanceService,"_process",before_commit):
            with self.assertRaisesRegex(RuntimeError,"simulated interruption"):
                self.tag(START,100,"CHECK_IN")
        self.assertEqual(snapshots,[()])
        self.assertEqual(self.query("SELECT COUNT(*) FROM attendance_events"),[(0,)])
        self.assertFalse(self.compare.month(query).rows)
        self.assertEqual(self.tag(START+10,110,"AUTO").outcome,"CHECK_IN")
        self.assertEqual(len(self.compare.month(query).rows),1)
        self.integrity()

    def test_wal_cli_and_gui_writes_during_admin_snapshot(self):
        self.assertEqual(self.query("PRAGMA journal_mode")[0][0],"wal")
        q = Q(2027,1,employee_id="b")
        with ThreadPoolExecutor(1) as pool:
            for i, action in enumerate(("AUTO","AUTO","CHECK_IN","CHECK_OUT")):
                with self.access.authorized_connection() as (conn,_):
                    sql = "SELECT COUNT(*) FROM attendance_events"
                    self.assertEqual(conn.execute(sql).fetchone()[0],i)
                    job = pool.submit(self.tag, START+i*3600, 100+i*3600, action)
                    self.assertEqual(job.result(timeout=10).outcome,("CHECK_IN","CHECK_OUT")[i%2])
                    self.assertEqual(conn.execute(sql).fetchone()[0],i)
                rows = self.compare.month(q).rows
                self.assertEqual(len(rows),i//2+1)
                self.assertEqual(rows[-1].records[0].check_out_at,None if i%2==0 else START+i*3600)
        self.integrity()


class Boundaries(Setup):
    def test_month_end_night_and_adjacent_day_projection(self):
        self.shift("night","b","2027-01-31","22:00","06:00",minutes=30)
        t = ts("2027-01-31 22:00")
        self.record("session","b",t,t+28800)
        self.add_break("pause","session",1800,t+10800)
        compare = ScheduleComparisonService(self.access,now=lambda:NOW)
        jan = compare.month(Q(2027,1,employee_id="b"))
        (row, labels), = day_rows(jan,date(2027,1,31))
        self.assertEqual(row.comparable_net_seconds,27000)
        self.assertIn("익일",str(labels))
        self.assertFalse(compare.month(Q(2027,2,employee_id="b")).rows)

    def test_normal_and_substitute_share_single_session(self):
        self.shift("early","b","2027-01-04","06:00","09:00",kind="CONTRACTED")
        self.op("register",self.snap,B)
        self.record("both","b",START-10800,START+21600)
        self.add_break("pause","both",1800)
        view = ScheduleComparisonService(self.access,now=lambda:NOW).month(Q(2027,1,employee_id="b"))
        row, = view.rows
        self.assertEqual(row.match_type,M.MANY_TO_ONE)
        self.assertIn(F.ALLOCATION_REQUIRED,row.flags)
        self.assertEqual(view.statistics[0].pending_count,1)
        self.assertIsNone(view.statistics[0].actual_seconds)
        self.assertEqual(view.statistics[0].comparable_seconds,0)


class LiveChecks(Setup):
    def setUp(self):
        super().setUp()
        self.compare = ScheduleComparisonService(self.access,now=lambda:NOW)
        self.q = Q(2027,1)
        self.day = date(2027,1,4)

    def page(self):
        from unittest.mock import Mock
        from types import SimpleNamespace
        from app.gui.components.schedule_comparison import ScheduleComparisonPanel
        from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
        panel = object.__new__(ScheduleComparisonPanel)
        panel.table,panel.status,panel.details,panel.badge,panel.go,panel.picker = [Mock() for _ in range(6)]
        panel.authorize = self.access.require_session
        panel.loader = Mock(side_effect=self.compare.month)
        panel.opener = Mock()
        panel.table.selected_ids.return_value = ("0",)
        panel.picker.current.return_value = -1
        panel.load(self.q)
        panel.show_day(self.day)
        page = object.__new__(OverallScheduleCalendar)
        page._visible = True
        page._snapshot = self.cal.month(self.q)
        page.comparison = panel
        page.authorize = panel.authorize
        page.winfo_viewable = Mock(return_value=True)
        page._drill = page.editor = None
        page.nav = SimpleNamespace(selected_date=self.day)
        page._live_compare = Mock()
        page._error = Mock(side_effect=lambda _:panel.clear())
        return page

    def test_split_sessions_live_refresh_without_redrawing_unchanged_table(self):
        page = self.page()
        p = page.comparison
        p.table.set_rows.reset_mock()
        page.poll_comparison()
        p.table.set_rows.assert_not_called()
        self.record("one","a",START,START+3600)
        page.poll_comparison()
        self.assertEqual(p.selected().records[0].record_id,"one")
        self.record("two","a",START+3600,START+21600)
        page.poll_comparison()
        self.assertEqual(p.selected().match_type,M.ONE_TO_MANY)
        self.assertIn(F.ALLOCATION_REQUIRED,p.selected().flags)
        self.assertIsNone(p.selected().comparable_net_seconds)

    def test_pause_and_session_expiry(self):
        page = self.page()
        page.comparison.loader.reset_mock()
        page.editor = object()
        page.poll_comparison()
        page.editor = None
        page._visible = False
        page.poll_comparison()
        page.comparison.loader.assert_not_called()
        page._visible = True
        self.elapsed += 60
        page.poll_comparison()
        page._live_compare.stop.assert_called_once()
        self.assertIsNone(page.comparison.view)

    def test_monthly_projection_becomes_comparable_after_break(self):
        from app.gui.pages.monthly_substitutions import MonthlyRoster
        from unittest.mock import Mock
        self.op("register",self.snap,B)
        self.record("sub","b",START,START+21600)
        r = object.__new__(MonthlyRoster)
        r.child = None
        r._query = self.q
        r.winfo_viewable = Mock(return_value=True)
        r.host = Mock(authorize=self.access.require_session,comparison_loader=self.compare.month)
        r.items = self.compare.month(self.q).statistics
        self.assertEqual(sum(x.pending_count for x in r.items),1)
        r.render = Mock()
        r.poll_statistics()
        r.render.assert_not_called()
        self.add_break("break","sub",1800)
        r.poll_statistics()
        r.render.assert_called_once()
        self.assertEqual(sum(x.actual_seconds for x in r.items),19800)
        r._query = None
        r.poll_statistics()
        r.render.assert_called_once()

    def test_tk_month_end_refresh_and_stop(self):
        import tkinter as tk
        from app.gui.theme import Theme
        from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
        from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
        from test_admin_substitution_gui import SPEC
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display required")
        self.addCleanup(root.destroy)
        root.geometry("1500x900")
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args)
        theme = Theme(root)
        day = date(2027,1,31)
        for cls,worker,kwargs in ((OverallScheduleCalendar,"b",{}),
                (EmployeeScheduleCalendar,"c",dict(employee_id="c",on_back=lambda:None))):
            self.shift("night"+worker,worker,day.isoformat(),"22:00","06:00",minutes=30)
            page = cls(root,theme,SPEC,lambda _:None,query_loader=self.cal.month,
                       authorize=self.access.require_session,today=lambda:day,
                       comparison_loader=self.compare.month,**kwargs)
            page.pack(fill="both",expand=True)
            page.on_show()
            root.update()
            self.assertTrue(page._live_compare.running)
            start = ts("2027-01-31 22:00")
            self.record(worker,worker,start,start+28800)
            self.add_break("rest"+worker,worker,1800)
            page.poll_comparison()
            root.update()
            row, = [r for r in page.comparison.rows.values() if r.employee_id==worker]
            self.assertEqual(row.comparable_net_seconds,27000)
            self.assertEqual(page.nav.selected_date,day)
            page.on_hide()
            self.assertFalse(page._live_compare.running)
            page.destroy()
        self.assertFalse(errors)
