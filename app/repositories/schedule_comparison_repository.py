"""Read in one authorized SQLite snapshot. No page cursor, no UID or audit text."""
from datetime import timedelta
from app.models.attendance_query import AttendanceQueryCriteria
from app.models.calendar_query import CalendarEmployee
from app.models.schedule_comparison import ActualSession
from app.repositories.calendar_query_repository import CalendarQueryRepository
from app.services.schedule_generation_policy import MIN_DATE, MAX_DATE, day_epoch


class ScheduleComparisonRepository:
    def __init__(self, attendance):
        self.attendance = attendance
        self.conn = attendance.conn
        self.calendar = CalendarQueryRepository(self.conn)

    def statement(self, branch, first, last, now, maximum, employee_id=None):
        # Share STEP 21's validation of breaks, clock evidence and VOID status.
        # Use observed epoch rather than an equality join on work_date. Include
        # records crossing the window and legacy rows with invalid timestamps.
        cte, args = self.attendance._filtered(
            branch, AttendanceQueryCriteria(employee_id=employee_id), now, maximum)
        args.update(lo=day_epoch(first), hi=day_epoch(last)+86400,
                    first=first.isoformat(), last=last.isoformat())
        return cte + """SELECT record_id,employee_id,work_date,check_in_at,check_out_at,
            query_status,gross_seconds,break_count,no_break_confirmed,break_seconds,invalid_time,invalid_break,
            check_in_clock_quality,check_out_clock_quality
            FROM filtered WHERE (check_in_at < :hi AND
                (check_in_at >= :lo OR check_out_at > :lo))
                OR (invalid_time=1 AND work_date BETWEEN :first AND :last)
            ORDER BY employee_id,check_in_at,record_id""", args

    def load(self, branch, criteria, first, last, now, maximum):
        employees = self.calendar.employee_rows(branch, criteria, first, last)
        people = tuple(CalendarEmployee(e.employee_id,e.employee_code,e.name,e.position,
                       e.workplace_code,e.hired_on,e.resigned_on,e.status) for e in employees)
        ids = {e.employee_id for e in people}
        if not ids:
            return (), (), (), (), ()
        # One day for overnight work, one further day for competing neighbours.
        left = max(MIN_DATE, first-timedelta(days=2))
        right = min(MAX_DATE, last+timedelta(days=2))
        rows = self.calendar.schedules.calendar_rows(branch, sorted(ids), left.isoformat(), right.isoformat())
        links = self.calendar.active_links(branch, tuple(s.schedule_id for s in rows))
        cancelled = self.calendar.cancelled_replacements(branch, rows)
        sessions = []
        for r in self.conn.execute(*self.statement(branch,left,right,now,maximum,criteria.employee_id)):
            if r["employee_id"] not in ids:
                continue
            suspect = "SUSPECT" in (r["check_in_clock_quality"],r["check_out_clock_quality"])
            rest = r["break_seconds"] if (r["break_count"] or r["no_break_confirmed"]) and not r["invalid_break"] else None
            sessions.append(ActualSession(r["record_id"],r["employee_id"],r["work_date"],
                r["check_in_at"],r["check_out_at"],r["query_status"],r["gross_seconds"],
                rest,suspect,bool(r["invalid_time"] or r["invalid_break"])))
        return people, rows, links, cancelled, tuple(sessions)
