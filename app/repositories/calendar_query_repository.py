"""Read-only v9 calendar snapshot, caller owns authenticated read transaction."""
from dataclasses import dataclass
from datetime import timedelta
from app.models.calendar_query import CalendarQueryUnavailable, CalendarTransfer
from app.database.schema_versions import schema_version
from app.models.work_schedule import WorkScheduleNotFound
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.services.schedule_generation_policy import MIN_DATE


@dataclass(frozen=True)
class ActiveLink:
    substitution_id: str
    original_id: str
    replacement_id: str
    start_at: int
    end_at: int
    transfer: CalendarTransfer | None = None


class CalendarQueryRepository:
    def __init__(self, conn):
        self.conn = conn
        self.employees = EmployeeRepository(conn)
        self.terms = EmploymentTermRepository(conn)
        self.schedules = WorkScheduleRepository(conn)

    def employee_rows(self, branch, criteria, first, last):
        if criteria.employee_id is not None:
            employee = self.employees.get(branch, criteria.employee_id)
            if employee is None:
                raise WorkScheduleNotFound("직원을 찾을 수 없습니다.")
            rows = (employee,)
        else:
            rows = []
            offset = 0
            while True:
                page = self.employees.search(branch, limit=500, offset=offset,
                                             workplace=criteria.workplace_code)
                rows.extend(e for e in page.items
                            if e.hired_on <= last.isoformat()
                            and (e.resigned_on is None or e.resigned_on >= (first-timedelta(days=1)).isoformat()))
                offset += len(page.items)
                if offset >= page.total or not page.items:
                    break
        needle = criteria.keyword.casefold()
        return tuple(e for e in rows
                     if (criteria.workplace_code is None or (e.workplace_code or "") == criteria.workplace_code)
                     and (criteria.position is None or e.position == criteria.position)
                     and (not needle or any(needle in (value or "").casefold()
                                            for value in (e.name, e.employee_code, e.position))))

    def day_types(self, branch, ids, first, last):
        result = {}
        for i in range(0, len(ids), 400):
            part = ids[i:i+400]
            marks = ",".join("?" for _ in part)
            for r in self.conn.execute(f"""SELECT d.employee_id,d.work_date,d.day_type
                FROM work_day_status d JOIN employees e ON e.employee_id=d.employee_id
                WHERE e.branch_id=? AND e.deleted_at IS NULL
                AND d.employee_id IN ({marks}) AND d.work_date BETWEEN ? AND ?""",
                (branch,*part,first,last)):
                result[(r["employee_id"], r["work_date"])] = r["day_type"]
        return result

    def active_links(self, branch, schedule_ids):
        # Match either side independently of HR filter, never cross the auth branch.
        # No reason or personal data needed for calendar rendering.
        result = {}
        site = "l.workplace_code" if schema_version(self.conn)>=10 else "NULL"
        for i in range(0, len(schedule_ids), 350):
            part = schedule_ids[i:i+350]
            marks = ",".join("?" for _ in part)
            rows = self.conn.execute(f"""SELECT l.substitution_id,l.original_schedule_id,l.replacement_schedule_id,
                r.start_at,r.end_at,r.status AS replacement_status,oe.branch_id AS original_branch,
                re.branch_id AS replacement_branch, {site} AS site,
                oe.name AS owner_name,oe.employee_code AS owner_code,
                re.name AS sub_name,re.employee_code AS sub_code
                FROM work_schedule_substitutions l
                JOIN work_schedules o ON o.schedule_id=l.original_schedule_id
                JOIN work_schedules r ON r.schedule_id=l.replacement_schedule_id
                JOIN employees oe ON oe.employee_id=o.employee_id
                JOIN employees re ON re.employee_id=r.employee_id
                WHERE l.status='ACTIVE' AND
                l.substitution_id IN (
                    SELECT substitution_id FROM work_schedule_substitutions
                    WHERE status='ACTIVE' AND original_schedule_id IN ({marks})
                    UNION ALL SELECT substitution_id FROM work_schedule_substitutions
                    WHERE status='ACTIVE' AND replacement_schedule_id IN ({marks}))
                AND (oe.branch_id=? OR re.branch_id=?)""",
                (*part,*part,branch,branch))
            for r in rows:
                if r["original_branch"] != branch or r["replacement_branch"] != branch or r["replacement_status"] != "PLANNED":
                    raise CalendarQueryUnavailable("대타 연결의 무결성을 확인하세요.")
                result[r["substitution_id"]] = ActiveLink(r["substitution_id"],r["original_schedule_id"],
                    r["replacement_schedule_id"],r["start_at"],r["end_at"],
                    CalendarTransfer(r["substitution_id"],r["start_at"],r["end_at"],
                                     r["owner_name"],r["owner_code"],r["sub_name"],r["sub_code"],r["site"]))
        return tuple(result[k] for k in sorted(result))

    def cancelled_replacements(self, branch, rows):
        # Keep historical replacements identifiable without reactivating a link.
        ids = [s.schedule_id for s in rows if s.status=="CANCELLED" and s.schedule_kind=="EXTRA"]
        result = set()
        for i in range(0,len(ids),400):
            part = ids[i:i+400]
            marks = ",".join("?" for _ in part)
            result.update(r[0] for r in self.conn.execute(f"""SELECT l.replacement_schedule_id
                FROM work_schedule_substitutions l
                JOIN work_schedules s ON s.schedule_id=l.replacement_schedule_id
                JOIN employees e ON e.employee_id=s.employee_id
                WHERE e.branch_id=? AND l.status='CANCELLED'
                AND l.replacement_schedule_id IN ({marks})""",(branch,*part)))
        return frozenset(result)

    def load(self, branch, criteria, first, last):
        employees = self.employee_rows(branch, criteria, first, last)
        ids = tuple(e.employee_id for e in employees)
        start, end = first.isoformat(), last.isoformat()
        # Include previous work_date for civil-day occupancy; never attribute its hours to this month.
        prior = max(MIN_DATE, first-timedelta(days=1)).isoformat()
        terms = self.terms.overlapping_many(branch, ids, start, end)
        schedules = self.schedules.calendar_rows(branch, ids, prior, end)
        day_types = self.day_types(branch, ids, start, end)
        links = self.active_links(branch, tuple(r.schedule_id for r in schedules))
        return employees, terms, schedules, day_types, links, self.cancelled_replacements(branch,schedules)
