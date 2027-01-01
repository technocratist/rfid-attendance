"""STEP 22-D Part 1: migrated v10 SQLite, real sessions, no production writes."""
from contextlib import closing
from dataclasses import replace
from time import perf_counter
from app.database.connection import get_connection
from app.models.auth import AuthError
from app.models.work_schedule import WorkScheduleConflict
from app.models.calendar_query import CalendarQueryValidationError
from app.models.schedule_comparison import (
    ScheduleComparisonCriteria as Q, ScheduleMatchType as M, ScheduleReviewFlag as F,
)
from app.repositories.schedule_comparison_repository import ScheduleComparisonRepository
from app.services.schedule_comparison_service import ScheduleComparisonService, MonthlySubstitutionService
from test_admin_substitution_gui import Setup, DAY, B
from test_admin_attendance_query import ts

START = ts(DAY+" 09:00")
END = START+21600
NOW = ts("2027-03-01 00:00")


class ComparisonTests(Setup):
    def setUp(self):
        super().setUp()
        self.now = NOW
        self.compare = ScheduleComparisonService(self.access,now=lambda:self.now)

    def view(self, employee="a", month=1):
        return self.compare.month(Q(2027,month,employee_id=employee))

    def test_shift_difference_seconds(self):
        self.shift("x","b",DAY,"09:00","18:00",minutes=60)
        self.record("r","b",START+600,START+34200)
        self.add_break("br","r",3600)
        r, = self.view("b").rows
        self.assertEqual((r.start_delta,r.end_delta,r.gross_delta,r.break_delta,r.net_delta),
                         (600,1800,1200,0,1200))
        self.assertEqual(r.flags,{F.LATE_SUSPECTED,F.OVERTIME_SUSPECTED,F.REVIEW_REQUIRED})

    def test_exact_and_two_breaks(self):
        self.shift("x","c",DAY,"09:00","15:00",minutes=30)
        self.record("r","c",START,END)
        self.add_break("b1","r",900,START+900)
        self.add_break("b2","r",900,START+3600)
        r, = self.view("c").rows
        self.assertEqual(r.flags,{F.MATCHED})
        self.assertEqual(r.comparable_net_seconds,19800)

    def test_no_rest_is_not_zero(self):
        self.record("r","a",START,END)
        r, = self.view().rows
        self.assertIsNone(r.records[0].break_seconds)
        self.assertIsNone(r.net_delta)
        self.assertIsNone(r.comparable_net_seconds)
        self.assertIn(F.BREAK_UNCONFIRMED,r.flags)

    def test_early_and_rest_difference(self):
        self.record("r","a",START,END-10)
        self.add_break("br","r",1200)
        r, = self.view().rows
        self.assertTrue({F.EARLY_LEAVE_SUSPECTED,F.BREAK_MISMATCH} <= r.flags)
        self.assertEqual(r.net_delta,-1210)

    def test_open_and_missing(self):
        self.now = START-1
        self.assertEqual(self.view().rows[0].flags,{F.UPCOMING})
        self.now = START+1
        self.assertIn(F.MISSING_CHECK_IN,self.view().rows[0].flags)
        self.record("r","a",START)
        self.assertEqual(self.view().rows[0].flags,{F.IN_PROGRESS})
        self.now = END+1
        self.assertIn(F.MISSING_CHECK_OUT,self.view().rows[0].flags)

    def test_touching_is_not_overlap(self):
        self.record("r","a",END,END+60)
        first, second = self.view().rows
        self.assertEqual(first.match_type,M.SCHEDULE_ONLY)
        self.assertEqual(second.match_type,M.ATTENDANCE_ONLY)
        self.assertIn(F.UNSCHEDULED,second.flags)

    def test_void_not_used(self):
        self.record("r","a",START,END,status="VOID",reason="무효")
        self.assertEqual({x.match_type for x in self.view().rows},{M.SCHEDULE_ONLY,M.EXCLUDED})

    def test_clock_hold_and_no_uid(self):
        self.assign("a",self.owner.admin_id)
        self.event("e",tagged=START,quality="SUSPECT",assignment="as",outcome="CHECK_IN",reason=None)
        self.record("r","a",START,END,check_in_event="e")
        self.add_break("br","r",60)
        r, = self.view().rows
        self.assertIn(F.CLOCK_UNTRUSTED,r.flags)
        self.assertIsNone(r.comparable_net_seconds)
        self.assertNotIn("0009876543",repr(r))

    def test_month_end_late_after_midnight(self):
        self.shift("night","c","2027-01-31","22:00","06:00")
        t = ts("2027-02-01 00:05")
        self.record("r","c",t,t+4*3600)
        r, = self.view("c").rows
        self.assertEqual(r.start_delta,7500)
        self.assertEqual(r.work_date,"2027-01-31")
        self.assertFalse(self.view("c",2).rows)

    def test_one_to_many(self):
        self.record("r1","a",START,START+3600)
        self.record("r2","a",START+4000,END)
        r, = self.view().rows
        self.assertEqual(r.match_type,M.ONE_TO_MANY)
        self.assertIn(F.ALLOCATION_REQUIRED,r.flags)
        self.assertIsNone(r.comparable_net_seconds)

    def test_many_to_many_transitive(self):
        self.shift("later","a",DAY,"15:00","18:00")
        self.record("r1","a",START,END+60)
        self.record("r2","a",END+120,END+3600)
        r, = self.view().rows
        self.assertEqual(r.match_type,M.MANY_TO_MANY)
        self.assertEqual(len(r.records),2)
        self.assertIn(F.ALLOCATION_REQUIRED,r.flags)

    def test_original_remaining_only(self):
        self.op("register",self.snap,replace(B,start="12:00",end="15:00"))
        self.record("r","a",START,START+10800)
        r, = self.view().rows
        self.assertEqual((r.end_delta,r.gross_delta),(0,0))

    def test_middle_gap_held(self):
        self.op("register",self.snap,replace(B,start="11:00",end="12:00"))
        self.record("r","a",START,END)
        r, = self.view().rows
        self.assertIn(F.ALLOCATION_REQUIRED,r.flags)

    def test_substitute_and_normal_combined(self):
        self.op("register",self.snap,B)
        self.shift("later","b",DAY,"15:00","18:00",kind="CONTRACTED")
        self.record("r","b",START,END+10800)
        self.add_break("br","r",1800)
        v = self.view("b")
        r, = v.rows
        self.assertEqual(r.match_type,M.MANY_TO_ONE)
        self.assertEqual(r.records[0].gross_seconds,32400)
        s, = v.statistics
        self.assertEqual((s.normal_days,s.count,s.pending_count,s.comparable_seconds),(1,1,1,0))
        self.assertIsNone(s.actual_seconds)

    def test_monthly_complete_upcoming_cancel_audit(self):
        state = self.op("register",self.snap,replace(B,pause="12:00",resume="12:30"))
        self.now = START-1
        self.assertEqual(self.view("b").statistics[0].upcoming_count,1)
        self.assertEqual(self.view().rows[0].flags,{F.EXCLUDED})
        self.now = NOW
        self.record("r","b",START,END)
        self.add_break("br","r",1800)
        tables = ("attendance_records","break_records","work_day_status","audit_logs","payroll","weekly_allowances")
        def snapshot():
            return [self.query("SELECT * FROM "+table) for table in tables]
        saved = snapshot()
        stats = MonthlySubstitutionService(self.access,now=lambda:NOW).month(Q(2027,1,employee_id="b"))
        s, = stats
        self.assertEqual((s.count,s.days,s.planned_seconds,s.actual_seconds),(1,1,19800,19800))
        self.assertEqual(saved,snapshot())
        self.assertNotIn(B.detail,repr(self.view("b"))+repr(saved))
        with self.assertRaises(WorkScheduleConflict):
            self.op("cancel",state,state.active[0].substitution_id,reason="취소")
        self.assertEqual(saved,snapshot())

    def test_cancel_before_tag_excluded(self):
        state = self.op("register",self.snap,B)
        self.op("cancel",state,state.active[0].substitution_id,reason="취소")
        self.record("r","b",START,END)
        v = self.view("b")
        self.assertEqual(v.statistics[0].count,0)
        self.assertEqual({r.match_type for r in v.rows},{M.EXCLUDED,M.ATTENDANCE_ONLY})

    def test_branch_filter_and_logout(self):
        self.second_branch()
        self.record("outside","foreign",START,END,branch="x")
        self.assertNotIn("outside",repr(self.view(None)))
        self.assertEqual(len(self.compare.month(Q(2027,1,keyword="김민수")).statistics),2)
        with self.assertRaises(CalendarQueryValidationError):
            self.view("a",13)
        self.access.auth.logout()
        with self.assertRaises(AuthError):
            self.view(None)

    def test_batch_and_plan(self):
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on)
                       VALUES(?,'b',?,?,'2026-01-01')""",
                       [(f"x{i}",f"X{i}",f"scale{i}") for i in range(60)])
            data = []
            for month in range(1,13):
                for day in range(1,21):
                    d = f"2026-{month:02}-{day:02}"
                    t = ts(d+" 09:00")
                    data.extend((f"{d}-{i}",f"x{i}",d,t,t+28800) for i in range(60))
            conn.executemany("""INSERT INTO attendance_records(record_id,employee_id,work_date,
               check_in_at,check_out_at,branch_id,status) VALUES(?,?,?,?,?,'b','COMPLETED')""",data)
            conn.executemany("""INSERT INTO work_schedules(schedule_id,employee_id,work_date,
               start_at,end_at,contracted_seconds) VALUES(?,?,?,?,?,28800)""",data)
            conn.executemany("""INSERT INTO break_records(break_id,record_id,duration_seconds,source)
                        VALUES(?,?,1800,'MANUAL')""",[(r[0],r[0]) for r in data])
            conn.commit()
        from datetime import date
        with self.compare.attendance._scope() as (repo, _, session):
            sql,args = ScheduleComparisonRepository(repo).statement(
                session.branch_id,date(2026,5,30),date(2026,7,2),NOW,57600)
            plan = [r[3] for r in repo.conn.execute("EXPLAIN QUERY PLAN "+sql,args)]
            print("SQLite plan:", *plan,sep="\n")
            self.assertTrue(any("ix_break_record" in line for line in plan))
            self.assertFalse(any(line.startswith("SCAN br ") for line in plan))
        start = perf_counter()
        v = self.compare.month(Q(2026,6,keyword="scale"))
        elapsed = perf_counter()-start
        print(f"14400 sessions / 14400 schedules / 14400 breaks, June 1200 pairs: {elapsed:.3f}s")
        self.assertEqual((len(v.rows),len(v.statistics)),(1200,60))
        self.assertEqual(len({r.records[0].record_id for r in v.rows}),1200)
        self.assertTrue(all(s.normal_days==20 for s in v.statistics))
        self.assertEqual(sum(r.comparable_net_seconds for r in v.rows),1200*27000)

    def test_same_day_two_assignments_partial_totals(self):
        self.op("register",self.snap,B)
        self.shift("later","a",DAY,"16:00","20:00",kind="CONTRACTED")
        self.op("register",self.op("load","later"),B)
        self.record("r","b",START,END)
        self.add_break("rest","r",1200)
        s, = self.view("b").statistics
        self.assertEqual((s.count,s.days,s.planned_seconds),(2,1,36000))
        self.assertEqual((s.comparable_seconds,s.comparable_count,s.pending_count),(20400,1,1))
        self.assertIsNone(s.actual_seconds)

    def test_service_hid_and_read_only(self):
        self.assign("a",self.owner.admin_id)
        self.assertEqual(self.tag(START,100,"CHECK_IN").outcome,"CHECK_IN")
        self.now = START+300
        self.assertIn(F.IN_PROGRESS,self.view().rows[0].flags)
        self.assertEqual(self.tag(END,21700,"CHECK_OUT").outcome,"CHECK_OUT")
        self.now = NOW
        before = self.query("SELECT * FROM attendance_events")
        row, = self.view().rows
        self.assertEqual(row.records[0].gross_seconds,21600)
        self.assertEqual(before,self.query("SELECT * FROM attendance_events"))

    def test_overlap_rest_is_never_counted(self):
        self.record("r","a",START,END)
        self.add_break("one","r",900,START+300)
        # Simulate legacy overlapping rows in this test-only temporary database.
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.add_break("two","r",900,START+400)
        self.write("DROP TRIGGER break_validate_insert")
        self.add_break("two","r",900,START+400)
        r, = self.view().rows
        self.assertTrue(r.needs_review)
        self.assertIsNone(r.comparable_net_seconds)

    def test_cross_month_many_to_one(self):
        self.shift("night","c","2027-01-31","22:00","00:00")
        self.shift("next","c","2027-02-01","00:00","03:00")
        t = ts("2027-01-31 22:00")
        self.record("r","c",t,t+18000)
        self.add_break("br","r",1200)
        for m in (1,2):
            r, = self.view("c",m).rows
            self.assertEqual(r.match_type,M.MANY_TO_ONE)
            self.assertTrue(r.work_date.startswith(f"2027-{m:02}"))
            self.assertIsNone(r.comparable_net_seconds)

    def test_review_not_counted(self):
        self.record("r","a",START,END,status="REVIEW",reason="check")
        self.add_break("br","r",1200)
        r, = self.view().rows
        self.assertTrue(r.needs_review)
        self.assertIsNone(r.comparable_net_seconds)

    def test_different_clock_month_without_overlap_is_not_paired(self):
        self.shift("night","c","2027-01-31","22:00","02:00")
        t = ts("2027-02-01 02:00")
        self.record("r","c",t,t+3600)
        self.assertEqual(self.view("c").rows[0].match_type,M.SCHEDULE_ONLY)
        self.assertEqual(self.view("c",2).rows[0].match_type,M.ATTENDANCE_ONLY)

    def test_expired_session_cannot_read_monthly(self):
        svc = MonthlySubstitutionService(self.access,now=lambda:NOW)
        self.elapsed += 60
        with self.assertRaises(AuthError):
            svc.month(Q(2027,1))

    def test_employee_filter_and_role(self):
        member,access,_ = self.manager()
        month = ScheduleComparisonService(access,now=lambda:NOW).month(
            Q(2027,1,workplace_code="SS_GN2",position="정규직"))
        self.assertEqual([s.employee.employee_id for s in month.statistics],["b"])
        self.assertFalse(month.rows)
        self.assertNotIn("phone",repr(month))
