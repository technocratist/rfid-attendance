"""Branch-scoped roster, contracts, substitutes and exceptions in one read snapshot."""
from collections import defaultdict
from app.models.calendar_query import CalendarQueryCriteria
from app.repositories.calendar_query_repository import CalendarQueryRepository
from app.repositories.settings_repository import SettingsRepository


class AttendanceBulkConfirmationRepository:
    def __init__(self, repo):
        self.repo = repo
        self.limit = SettingsRepository(repo.conn).positive_int("review_session_max_seconds")

    def load(self, first, last, site, employee=None):
        branch = self.repo.branch
        criteria = CalendarQueryCriteria(first.year, first.month, site, employee)
        employees, terms, shifts, types, links, cancelled = CalendarQueryRepository(
            self.repo.conn).load(branch, criteria, first, last)
        problems = defaultdict(set)
        # A subsequently ignored clock alert still needs manual judgment.
        for emp, day, state, quality, linked in self.repo.conn.execute("""
            SELECT r.employee_id,r.work_date,r.status,e.clock_quality,
                   c.employee_id=r.employee_id AND e.branch_id=r.branch_id
                   AND ((e.event_id=r.check_in_event_id AND e.outcome='CHECK_IN')
                     OR (e.event_id=r.check_out_event_id AND e.outcome='CHECK_OUT'))
            FROM attendance_records r
            LEFT JOIN attendance_events e ON e.event_id IN (r.check_in_event_id,r.check_out_event_id)
            LEFT JOIN card_assignments c ON c.assignment_id=e.assignment_id
            WHERE r.branch_id=? AND r.work_date BETWEEN ? AND ?
            AND (? IS NULL OR r.employee_id=?)""",
            (branch, first.isoformat(), last.isoformat(), employee, employee)):
            if state=="VOID":
                problems[emp,day].add("무효 이력")
            elif quality=="SUSPECT":
                problems[emp,day].add("시각 이상")
            elif not linked and state=="COMPLETED":
                problems[emp,day].add("RFID 원본 연결 확인")
        return employees, terms, shifts, types, links, cancelled, problems
