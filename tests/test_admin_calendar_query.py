"""STEP 22-B PART 1: real v9 SQLite, authenticated reads, no GUI or live DB."""
from contextlib import closing
from dataclasses import replace
from datetime import date
from unittest.mock import patch
import unittest

from app.database.connection import get_connection
from app.gui.variable_schedule_draft import month_cells
from app.models.auth import AuthError, SessionRequired
from app.models.calendar_query import CalendarQueryCriteria as Q, CalendarDayStatus as S, CalendarQueryValidationError, CalendarQueryUnavailable
from app.models.employment_term import EmploymentTermInput
from app.models.variable_schedule import VariableShift
from app.models.work_schedule import WeekdayTemplate, WorkScheduleInput, WorkScheduleNotFound
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.services.calendar_query_service import CalendarQueryService
from app.services.employment_term_service import EmploymentTermService
from app.services.schedule_generation_service import ScheduleGenerationService
from test_admin_attendance_query import QueryFixture, ts


P=(WeekdayTemplate(0,540,900,720,780), WeekdayTemplate(6,1140,1560))
BASE=EmploymentTermInput("2027-01-01","2027-02-01",12000,"FIXED",
    12*3600,2,conditions_confirmed=1,weekday_templates=P)


class DateTests(unittest.TestCase):
    def test_leap_and_firstweekday(self):
        sun=month_cells(2028,2)
        mon=month_cells(2028,2,0)
        self.assertEqual((len(sun),len(mon)),(42,42))
        self.assertEqual(tuple(n for n in sun if n),tuple(range(1,30)))
        self.assertEqual((sun.index(1),mon.index(1)),(2,1))
        self.assertEqual(month_cells(2027,1).index(1),5)
        for q in ((2027,13),(2027,1,7),(2027,True),(9999,1),(1969,12)):
            with self.assertRaises(CalendarQueryValidationError):month_cells(*q)


class CalendarTests(QueryFixture):
    VERSION=9
    def setUp(self):
        super().setUp()
        self.cal=CalendarQueryService(self.access)
        self.employee("a","김민수","001")
        self.employee("b","박준범","002","SS_GN2")
        self.employee("c","이서연","003",None)
        clock=patch("app.services.schedule_sync_policy.today_kst",return_value=date(2027,1,1))
        clock.start(); self.addCleanup(clock.stop)
        self.contracts=EmploymentTermService(self.access)

    def term(self,ident,employee="a",data=BASE,branch="b"):
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            r=EmploymentTermRepository(c).insert(branch,employee,ident,data)
            c.commit();return r

    def shift(self,ident,employee,day,start,end,*,kind="CONTRACTED",breaks=0,
              bounds=None,term=None,branch="b"):
        s,e=ts(day+" "+start),ts(day+" "+end)
        if e<=s:e+=86400
        b0,b1=(None,None) if bounds is None else bounds
        value=WorkScheduleInput(day,s,e,breaks,e-s-breaks if kind=="CONTRACTED" else 0,
            kind,term_id=term,break_start_at=b0,break_end_at=b1)
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            result=WorkScheduleRepository(c).insert(branch,employee,ident,value)
            c.commit();return result

    def cancel(self,ident):
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            r=WorkScheduleRepository(c)
            r.cancel("b",ident,expected=r.get("b",ident))
            c.commit()

    def link(self,original,replacement,ident="link"):
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            WorkScheduleRepository(c).link_substitution("b",ident,original,replacement,
                reason="test",admin_id=self.owner.admin_id)
            c.commit()

    def day_type(self,employee,day,kind,attendance="PENDING"):
        self.write("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type,attendance_status)
                        VALUES(?,?,?,?,?)""",(employee+day,employee,day,kind,attendance))

    def test_empty_employee_and_uncontracted_month(self):
        p=self.cal.employee_month("a",2027,1)
        self.assertEqual(len(p.days),31)
        self.assertTrue(all(d.status==S.OUTSIDE_CONTRACT for d in p.days))
        self.assertEqual(p.statistics.shift_count,0)

    def test_expected_missing_vs_regular_off_and_no_write(self):
        self.term("raw")
        before=self.query("SELECT * FROM work_schedules")
        p=self.cal.employee_month("a",2027,1)
        self.assertEqual(p.days[3].status,S.MISSING) # Mon
        self.assertEqual(p.days[4].status,S.REGULAR_OFF)
        self.assertEqual(p.statistics.missing_count,9)
        self.assertEqual(self.query("SELECT * FROM work_schedules"),before)

    def test_actual_generation_and_month_boundary_overnight(self):
        t=self.contracts.register("a",BASE)
        p=self.cal.month(Q(2027,1,employee_id="a"))
        self.assertEqual((p.statistics.shift_count,p.statistics.missing_count,p.statistics.work_day_count),(9,0,9))
        self.assertEqual(p.days[2].statistics.net_seconds,7*3600)
        # Last Jan Sunday 31 Jan 19:00-02:00 stays attributed to Jan; Feb civil day includes spill.
        next_month=self.cal.month(Q(2027,2,employee_id="a"))
        self.assertEqual(next_month.statistics.gross_seconds,0)
        self.assertEqual(next_month.days[0].timeline_shifts[0].shift.work_date,"2027-01-31")
        self.assertEqual(next_month.days[0].timeline[0].scheduled_count,1)
        self.assertEqual(next_month.days[0].timeline[0].end_at,ts("2027-02-01 02:00"))
        self.assertEqual(p.employees[0].contracts[0].term_id,t.term_id)

    def test_explicit_off_and_cancelled_and_review_not_absence(self):
        self.term("raw")
        self.day_type("a","2027-01-04","OFF")
        self.shift("cancel","a","2027-01-10","19:00","02:00",term="raw")
        self.cancel("cancel")
        self.day_type("a","2027-01-11","CONTRACTED","ABSENT")
        self.shift("conflict","a","2027-01-18","09:00","15:00",term="raw")
        self.day_type("a","2027-01-18","OFF")
        p=self.cal.employee_month("a",2027,1)
        self.assertEqual([p.days[i-1].status for i in (4,10,11,18)],
                         [S.DESIGNATED_OFF,S.CANCELLED,S.MISSING,S.REVIEW])
        self.assertEqual(p.statistics.cancelled_shift_count,1)
        self.assertEqual(p.statistics.shift_count,1)

    def test_unconfirmed_and_unassigned_variable_dates(self):
        self.term("legacy", data=replace(BASE,conditions_confirmed=0,weekday_templates=()))
        v=EmploymentTermInput("2027-01-01","2027-02-01",12000,"VARIABLE",
                               conditions_confirmed=1,
                               variable_shifts=(VariableShift("2027-01-04",540,840),))
        self.term("variable","b",v)
        a=self.cal.employee_month("a",2027,1)
        b=self.cal.employee_month("b",2027,1)
        self.assertEqual(a.days[3].status,S.UNSPECIFIED)
        self.assertEqual((b.days[3].status,b.days[4].status),(S.MISSING,S.UNSPECIFIED))

    def test_month_mid_contract_change_and_exclusive_end(self):
        self.term("old",data=replace(BASE,effective_from="2026-12-01",effective_to="2027-01-16"))
        self.term("new",data=replace(BASE,effective_from="2027-01-16",effective_to="2027-02-01",
            weekday_templates=(WeekdayTemplate(5,540,840),),weekly_contract_days=1,weekly_contract_seconds=18000))
        p=self.cal.employee_month("a",2027,1)
        self.assertEqual([t.term_id for t in p.contracts],["old","new"])
        self.assertEqual((p.days[14].contract_id,p.days[15].contract_id,p.days[15].status),("old","new",S.MISSING))
        self.assertEqual(p.days[16].status,S.REGULAR_OFF)

    def test_day_multiple_rows_distinct_staff_and_exact_breaks(self):
        self.term("a-term")
        self.shift("one","a","2027-01-04","09:00","12:00",breaks=1800,
                   bounds=(ts("2027-01-04 10:00"),ts("2027-01-04 10:30")))
        self.shift("two","a","2027-01-04","13:00","15:00",kind="EXTRA")
        self.shift("three","b","2027-01-04","10:00","13:30",kind="EXTRA")
        day=self.cal.daily("2027-01-04")
        self.assertEqual((day.statistics.employee_count,day.statistics.shift_count,day.statistics.work_day_count),(2,3,2))
        self.assertEqual(day.statistics.net_seconds,8*3600)
        at=next(x for x in day.timeline if x.start_at<=ts("2027-01-04 10:15")<x.end_at)
        self.assertEqual((at.scheduled_count,at.on_duty_min_count,at.on_duty_max_count),(2,1,1))
        self.assertEqual(len(day.planned_employees),2)

    def test_extra_does_not_hide_missing_normal(self):
        self.term("raw")
        self.shift("extra","a","2027-01-04","16:00","18:00",kind="EXTRA")
        day=self.cal.employee_month("a",2027,1).days[3]
        self.assertEqual(day.status,S.WORK);self.assertTrue(day.missing_normal)

    def test_substitute_partial_and_full_coverage(self):
        self.term("raw")
        self.shift("o","a","2027-01-04","09:00","15:00",breaks=3600,
                   bounds=(ts("2027-01-04 12:00"),ts("2027-01-04 13:00")))
        self.shift("r","b","2027-01-04","12:00","15:00",kind="EXTRA")
        self.link("o","r")
        day=self.cal.daily("2027-01-04")
        self.assertEqual((day.statistics.gross_seconds,day.statistics.net_seconds,day.statistics.substitute_shift_count),(6*3600,6*3600,1))
        a=next(e for e in day.employees if e.employee.employee_id=="a")
        self.assertEqual(a.day.shifts[0].gross_seconds,3*3600)
        self.shift("o2","a","2027-01-11","09:00","15:00")
        self.shift("r2","b","2027-01-11","09:00","15:00",kind="EXTRA")
        self.link("o2","r2","link2")
        day=self.cal.daily("2027-01-11")
        self.assertEqual(day.statistics.employee_count,1)
        self.assertEqual(day.employees[0].day.status,S.SUBSTITUTED)

    def test_legacy_untimed_break_range_and_partial_unknown(self):
        self.shift("o","a","2027-01-04","09:00","15:00",breaks=3600)
        d=self.cal.daily("2027-01-04")
        self.assertEqual(d.statistics.net_seconds,5*3600)
        at=next(x for x in d.timeline if x.scheduled_count)
        self.assertEqual((at.on_duty_min_count,at.on_duty_max_count),(0,1))
        self.shift("r","b","2027-01-04","12:00","15:00",kind="EXTRA")
        self.link("o","r")
        d=self.cal.daily("2027-01-04")
        self.assertIsNone(d.statistics.net_seconds)
        self.assertEqual(d.statistics.unknown_break_shift_count,1)

    def test_scope_and_search_and_no_phone(self):
        self.second_branch()
        self.term("foreign-term","foreign",branch="x")
        self.shift("foreign-shift","foreign","2027-01-04","09:00","15:00",branch="x")
        self.term("a-term")
        self.shift("a-shift","a","2027-01-04","09:00","15:00")
        p=self.cal.month(Q(2027,1,workplace_code="SS_GN1"))
        self.assertEqual([v.employee.employee_id for v in p.employees],["a"])
        self.assertFalse(hasattr(p.employees[0].employee,"phone"))
        self.assertEqual(p.statistics.employee_count,1)
        self.assertEqual(len(self.cal.month(Q(2027,1,keyword="김")).employees),1)
        self.assertEqual(len(self.cal.month(Q(2027,1,keyword="' OR 1=1 --")).employees),0)
        self.assertEqual([v.employee.employee_id for v in self.cal.month(Q(2027,1,workplace_code="")).employees],["c"])
        with self.assertRaises(WorkScheduleNotFound):self.cal.employee_month("foreign",2027,1)
        _,access,_=self.manager()
        self.assertEqual(CalendarQueryService(access).month(Q(2027,1)).statistics,p.statistics)

    def test_validation_session_and_schema(self):
        for q in (Q(2027,2,workplace_code="OTHER"),Q(2027,2,employee_id=""),Q(2027,2,employee_id="a",keyword="x")):
            with self.assertRaises(CalendarQueryValidationError):self.cal.month(q)
        with self.assertRaises(SessionRequired):CalendarQueryService(None)
        self.owner_access=self.access
        self.access.auth.logout()
        with self.assertRaises(AuthError):self.cal.month(Q(2027,1))

    def test_resigned_previous_day_carry_in(self):
        self.shift("night","a","2027-01-31","22:00","02:00",kind="EXTRA")
        self.write("UPDATE employees SET status='RESIGNED',resigned_on='2027-01-31',revision=revision+1 WHERE employee_id='a'")
        p=self.cal.month(Q(2027,2))
        self.assertEqual(p.statistics.shift_count,0)
        self.assertEqual(p.days[0].timeline_shifts[0].employee.employee_id,"a")

    def test_sixty_employees_bulk_month(self):
        # Insert 60 employees incl existing 3, two shifts per work_date for each.
        for i in range(57):self.employee(f"staff{i:02}")
        people=[row[0] for row in self.query("SELECT employee_id FROM employees")]
        self.assertEqual(len(people),60)
        with closing(get_connection(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            r=EmploymentTermRepository(c); w=WorkScheduleRepository(c)
            from app.services.schedule_generation_policy import expand
            from app.repositories.employee_repository import EmployeeRepository
            er=EmployeeRepository(c)
            for ident in people:
                t=r.insert("b",ident,"term"+ident,BASE)
                for s in expand(t,er.get("b",ident),"2027-01-01","2027-01-31"):
                    w.insert("b",ident,ident+s.work_date,s)
            c.commit()
        p=self.cal.month(Q(2027,1))
        self.assertEqual((len(p.employees),p.statistics.shift_count,p.statistics.employee_count),(60,540,60))
        self.assertEqual(p.statistics.missing_count,0)
        self.assertEqual(p.days[3].statistics.employee_count,60)


class V8Tests(QueryFixture):
    VERSION=8
    def test_not_supported(self):
        with self.assertRaises(CalendarQueryUnavailable):
            CalendarQueryService(self.access).month(Q(2027,1))
