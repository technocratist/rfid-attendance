"""Comparison and roster projections. No persistence or approval side effects."""
from collections import defaultdict
from app.database.schema_versions import schema_version
from app.models.calendar_query import CalendarQueryUnavailable
from app.models.schedule_comparison import ComparisonMonth, MonthlySubstitutionStatistics
from app.repositories.schedule_comparison_repository import ScheduleComparisonRepository
from app.services.attendance_query_service import AttendanceQueryService
from app.services.calendar_query_service import _criteria
from app.services.calendar_statistics import shift_views
from app.services.schedule_attendance_matcher import ScheduleAttendanceMatcher
from app.services.schedule_comparison_policy import ScheduleComparisonPolicy


def _statistics(people, rows, month, now):
    grouped = defaultdict(list)
    for row in rows:
        for shift in row.schedules:
            if shift.segments and shift.work_date.startswith(month):
                grouped[shift.employee_id].append((shift,row))
    for employee in people:
        items = grouped[employee.employee_id]
        normal = {s.work_date for s,_ in items if s.kind == "NORMAL"}
        subs = [(s,r) for s,r in items if s.kind == "SUBSTITUTE"]
        planned = [s.net_seconds for s,_ in subs]
        known = [r.comparable_net_seconds for _,r in subs if r.comparable_net_seconds is not None]
        future = sum(s.start_at > now and not r.records for s,r in subs)
        yield MonthlySubstitutionStatistics(
            employee,len(normal),len(subs),len({s.work_date for s,_ in subs}),
            None if None in planned else sum(planned),sum(known),len(known),
            future,len(subs)-future-len(known),sum(r.needs_review for _,r in subs))


class ScheduleComparisonService:
    def __init__(self, access, *, now=None):
        self.attendance = AttendanceQueryService(access,now=now)

    def month(self, criteria):
        first,last,_ = _criteria(criteria)
        prefix = first.isoformat()[:7]
        with self.attendance._scope() as (attendance, _, session):
            if schema_version(attendance.conn) not in (10, 11, 12):
                raise CalendarQueryUnavailable("예정·실제 비교에는 v10~v12 DB가 필요합니다.")
            now, maximum = self.attendance._clock(attendance)
            people, raw, links, cancelled, records = ScheduleComparisonRepository(attendance).load(
                session.branch_id,criteria,first,last,now,maximum)
            shifts = shift_views(raw,links,cancelled)
            exempt=defaultdict(list)
            policy=lambda row:None
            if schema_version(attendance.conn) in (11, 12):
                from app.services.attendance_tolerance import display_policy
                policy=display_policy(attendance.conn,session.branch_id,first.isoformat(),last.isoformat())
                for emp,x,y in attendance.conn.execute("""SELECT employee_id,start_date,end_date
                    FROM employee_leaves JOIN employees USING(employee_id)
                    WHERE branch_id=? AND employee_leaves.status='APPROVED'
                    AND start_date<=? AND end_date>=?""",(session.branch_id,last.isoformat(),first.isoformat())):
                    exempt[emp].append((x,y))
            rows = []
            for kind,plans,actual in ScheduleAttendanceMatcher.groups(shifts,records):
                # A cross-month ambiguous component is visible to both months,
                # but has no allocated seconds. Only in-month plans count here.
                local = [s for s in (plans or actual) if s.work_date.startswith(prefix)]
                if not local:
                    continue
                ordered = tuple(local + [p for p in plans if not p.work_date.startswith(prefix)]) if plans else ()
                row=ScheduleComparisonPolicy.compare(kind,ordered,actual,now,policy(local[0]))
                if not actual and any(x<=row.work_date<=y for x,y in exempt[row.employee_id]):
                    from dataclasses import replace
                    from app.models.schedule_comparison import ScheduleReviewFlag as F
                    if F.MISSING_CHECK_IN in row.flags:
                        row=replace(row,flags=frozenset({F.EXCLUDED}))
                rows.append(row)
            rows.sort(key=lambda r: (r.work_date,r.employee_id,
                r.schedules[0].start_at if r.schedules else r.records[0].check_in_at))
            return ComparisonMonth(criteria,now,tuple(rows),tuple(_statistics(people,rows,prefix,now)))


class MonthlySubstitutionService:
    def __init__(self, access, *, now=None):
        self.comparison = ScheduleComparisonService(access,now=now)

    def month(self, criteria):
        return self.comparison.month(criteria).statistics
