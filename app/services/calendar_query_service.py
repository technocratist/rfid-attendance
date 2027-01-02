"""Authenticated, consistent, read-only calendar queries for STEP 22-B."""
from collections import defaultdict
from datetime import timedelta
import sqlite3
from app.database.schema_versions import schema_version, supports_attendance_schema
from app.models.auth import ADMIN, SUPER_ADMIN, SessionRequired
from app.models.calendar_query import (
    CalendarQueryCriteria, CalendarQueryValidationError, CalendarQueryUnavailable, CalendarEmployee,
    CalendarContract, EmployeeCalendarView, DailyEmployeeView, DailyScheduleView, BranchCalendarView,
)
from app.models.employee import WORKPLACES
from app.models.work_schedule import WorkScheduleError, WorkScheduleNotFound
from app.repositories.calendar_query_repository import CalendarQueryRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.calendar_dates import month_bounds, month_cells
from app.services.calendar_day_status_policy import classify_day
from app.services.calendar_statistics import shift_views, statistics, timeline
from app.services.schedule_generation_policy import day_epoch, valid_term, parse_day


def _criteria(q):
    if not isinstance(q,CalendarQueryCriteria):
        raise CalendarQueryValidationError("달력 조회 조건을 확인하세요.")
    first,last=month_bounds(q.year,q.month)
    cells=month_cells(q.year,q.month,q.firstweekday)
    if q.workplace_code is not None and (not isinstance(q.workplace_code,str) or
                                          q.workplace_code not in (*WORKPLACES,"")):
        raise CalendarQueryValidationError("소속 지점을 확인하세요.")
    for value,allow_none,limit in ((q.employee_id,True,128),(q.keyword,False,100),(q.position,True,100)):
        if value is None and allow_none:
            continue
        if not isinstance(value,str) or len(value)>limit or "\x00" in value:
            raise CalendarQueryValidationError("직원 검색 조건을 확인하세요.")
    if q.employee_id is not None and (not q.employee_id.strip() or q.workplace_code is not None or q.keyword or q.position is not None):
        raise CalendarQueryValidationError("개인 달력은 직원 식별자로 조회하세요.")
    return first,last,cells


class CalendarQueryService:
    def __init__(self, access):
        if not isinstance(access,AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access=access

    def month(self, criteria):
        first,last,cells=_criteria(criteria)
        with self._access.authorized_connection() as (conn,session):
            try:
                if session.role not in (ADMIN,SUPER_ADMIN) or schema_version(conn) not in (9, 10, 11, 12) or not supports_attendance_schema(conn):
                    raise CalendarQueryUnavailable("근무 달력은 정상적인 v9~v12 DB와 관리자 인증이 필요합니다.")
                repo=CalendarQueryRepository(conn)
                employees,terms,rows,day_types,links,cancelled=repo.load(session.branch_id,criteria,first,last)
                return self._build(criteria,first,last,cells,employees,terms,rows,day_types,links,cancelled)
            except sqlite3.Error:
                raise CalendarQueryUnavailable("근무 달력 DB 조회에 실패했습니다.") from None

    def employee_month(self, employee_id, year, month, *, firstweekday=6):
        view=self.month(CalendarQueryCriteria(year,month,employee_id=employee_id,firstweekday=firstweekday))
        if len(view.employees)!=1:
            raise WorkScheduleNotFound("직원을 찾을 수 없습니다.")
        return view.employees[0]

    def daily(self, work_date, *, workplace_code=None, keyword="", position=None, employee_id=None):
        day=parse_day(work_date)
        view=self.month(CalendarQueryCriteria(day.year,day.month,workplace_code,employee_id,keyword,position))
        return view.days[day.day-1]

    @staticmethod
    def _build(criteria,first,last,cells,employees,terms,rows,day_types,links,cancelled=frozenset()):
        shifts=shift_views(rows,links,cancelled)
        by_term=defaultdict(list)
        by_day=defaultdict(list)
        invalid=set()
        for t in terms:
            by_term[t.employee_id].append(t)
            try:
                valid_term(t)
            except WorkScheduleError:
                invalid.add(t.term_id)
        for s in shifts:
            by_day[s.employee_id,s.work_date].append(s)
        views=[]
        daily_rows=defaultdict(list)
        staff={}
        carry_ids={s.employee_id for s in shifts if s.work_date<first.isoformat()
                   and any(seg.end_at>day_epoch(first) for seg in s.segments)}
        for employee in employees:
            ident=employee.employee_id
            if (criteria.employee_id is None and employee.resigned_on is not None and
                    employee.resigned_on<first.isoformat() and ident not in carry_ids):
                continue
            person=CalendarEmployee(ident,employee.employee_code,employee.name,employee.position,
                employee.workplace_code,employee.hired_on,employee.resigned_on,employee.status)
            staff[ident]=person
            own_terms=tuple(by_term[ident])
            days=[]
            for offset in range((last-first).days+1):
                day=first+timedelta(days=offset)
                key=day.isoformat()
                detail=classify_day(employee,day,own_terms,tuple(by_day[ident,key]),
                                    day_types.get((ident,key)),invalid)
                days.append(detail)
                daily_rows[key].append(DailyEmployeeView(person,detail))
            contracts=tuple(CalendarContract(t.term_id,t.effective_from,t.effective_to,
                            t.schedule_type,bool(t.conditions_confirmed)) for t in own_terms)
            views.append(EmployeeCalendarView(person,contracts,tuple(days),statistics((ident,d) for d in days)))
        daily=[]
        visible_shifts=tuple(s for s in shifts if s.employee_id in staff)
        by_start_day=defaultdict(list)
        for s in visible_shifts:
            by_start_day[s.work_date].append(s)
        for offset in range((last-first).days+1):
            day=first+timedelta(days=offset)
            key=day.isoformat()
            items=tuple(daily_rows[key])
            # v9 shifts last <=24h; civil-day overlap may only originate today or yesterday.
            candidates=(*by_start_day[(day-timedelta(days=1)).isoformat()],*by_start_day[key])
            timeline_shifts,bands=timeline(candidates,staff,day_epoch(day),day_epoch(day+timedelta(days=1)))
            daily.append(DailyScheduleView(key,items,statistics((v.employee.employee_id,v.day) for v in items),
                                           timeline_shifts,bands))
        overall=statistics((v.employee.employee_id,d) for v in views for d in v.days)
        return BranchCalendarView(criteria.year,criteria.month,criteria.firstweekday,cells,tuple(views),tuple(daily),overall)
