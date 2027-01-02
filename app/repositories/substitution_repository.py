"""Branch-scoped history. No private free text is returned to list/snapshot callers."""
import sqlite3
from app.database.schema_versions import schema_version, substitution_schema_complete
from app.models.substitution import Substitution
from app.models.work_schedule import WorkScheduleConflict, WorkScheduleUnavailable

_SELECT = """SELECT l.substitution_id,l.original_schedule_id,l.replacement_schedule_id,
 l.status,l.created_at,l.created_by,l.cancelled_at,l.cancelled_by,l.workplace_code,
 l.reason_code,l.previous_substitution_id,o.employee_id AS original_employee_id,
 r.employee_id,r.work_date,r.start_at,r.end_at,r.planned_break_seconds,
 r.break_start_at,r.break_end_at,r.revision
 FROM work_schedule_substitutions l
 JOIN work_schedules o ON o.schedule_id=l.original_schedule_id
 JOIN work_schedules r ON r.schedule_id=l.replacement_schedule_id
 JOIN employees a ON a.employee_id=o.employee_id
 JOIN employees b ON b.employee_id=r.employee_id
 WHERE a.branch_id=? AND b.branch_id=?"""


class SubstitutionRepository:
    def __init__(self, conn, branch_id):
        if schema_version(conn) not in (10, 11, 12) or not substitution_schema_complete(conn):
            raise WorkScheduleUnavailable("대타근무 관리에는 v10~v12 DB가 필요합니다.")
        self.conn = conn
        self.branch = branch_id

    def search(self, *, original_schedule_id=None, employee_id=None, start_date=None,
               end_date=None, status=None, substitution_id=None):
        sql = _SELECT
        params = [self.branch, self.branch]
        for clause, value in (("l.original_schedule_id=?", original_schedule_id),
                              ("r.work_date>=?", start_date), ("r.work_date<=?", end_date),
                              ("l.status=?", status), ("l.substitution_id=?", substitution_id)):
            if value is not None:
                sql += " AND " + clause
                params.append(value)
        if employee_id is not None:
            sql += " AND (o.employee_id=? OR r.employee_id=?)"
            params.extend((employee_id, employee_id))
        return tuple(Substitution(*row) for row in self.conn.execute(
            sql + " ORDER BY l.created_at,l.rowid", params))

    def get(self, substitution_id):
        if not substitution_id:
            return None
        return next(iter(self.search(substitution_id=substitution_id)), None)

    def previous_detail(self, ident):
        """Private write-side lookup. Never project free text into list or preview DTOs."""
        if self.get(ident) is None:
            raise WorkScheduleConflict("변경할 대타 배정을 다시 조회하세요.")
        return self.conn.execute("SELECT reason FROM work_schedule_substitutions WHERE substitution_id=?",
                                 (ident,)).fetchone()[0]

    def insert(self, ident, original, replacement, command, admin_id, previous=None):
        if not self.conn.in_transaction:
            raise RuntimeError("transaction required")
        try:
            cur = self.conn.execute("""INSERT INTO work_schedule_substitutions
                (substitution_id,original_schedule_id,replacement_schedule_id,workplace_code,
                 reason_code,reason,created_by,previous_substitution_id)
                SELECT ?,o.schedule_id,r.schedule_id,?,?,?,?,? FROM work_schedules o
                JOIN employees a ON a.employee_id=o.employee_id
                JOIN work_schedules r ON r.schedule_id=?
                JOIN employees b ON b.employee_id=r.employee_id
                WHERE o.schedule_id=? AND a.branch_id=? AND b.branch_id=? AND b.employee_id=?""",
                (ident,command.workplace_code,command.reason_code,command.detail.strip() or command.reason_code,
                 admin_id,previous,replacement,original,self.branch,self.branch,command.employee_id))
        except sqlite3.IntegrityError:
            raise WorkScheduleConflict("대타 일정 연결 또는 중복 배정을 확인하세요.") from None
        if cur.rowcount != 1:
            raise WorkScheduleConflict("같은 관리 지점의 일정만 연결할 수 있습니다.")

    def cancel(self, expected, reason, admin_id):
        if not self.conn.in_transaction:
            raise RuntimeError("transaction required")
        if self.get(expected.substitution_id) != expected:
            raise WorkScheduleConflict("대타 연결을 다시 확인하세요.")
        cur = self.conn.execute("""UPDATE work_schedule_substitutions SET status='CANCELLED',
            cancel_reason=?,cancelled_by=?,cancelled_at=unixepoch()
            WHERE substitution_id=? AND status='ACTIVE'""",
            (reason,admin_id,expected.substitution_id))
        if cur.rowcount != 1:
            raise WorkScheduleConflict("이미 취소된 대타 일정입니다.")
