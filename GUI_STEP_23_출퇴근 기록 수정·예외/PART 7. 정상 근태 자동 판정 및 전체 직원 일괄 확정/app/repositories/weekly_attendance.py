"""v11. All mutating calls belong to the caller's authenticated transaction."""
from uuid import uuid4


class WeeklyAttendanceRepository:
    def __init__(self, repo, employee):
        self.db, self.emp, self.branch = repo.conn, employee, repo.branch

    def one(self, sql, *args):
        row = self.db.execute(sql, (self.emp, *args)).fetchone()
        return dict(row) if row else None

    def contract(self, day):
        return self.one("""SELECT term_id,week_start_weekday,weekly_contract_seconds,
            weekly_contract_days,normal_worker_days_per_week,hourly_wage_krw,schedule_type,
            weekly_rest_weekday,conditions_confirmed FROM employment_terms
            WHERE employee_id=? AND effective_from<=? AND (effective_to IS NULL OR effective_to>?)""", day, day)

    def active(self, day):
        return self.one("""SELECT * FROM weekly_attendance_confirmations WHERE employee_id=?
            AND week_start<=? AND week_end>? AND revoked_at IS NULL""", day, day)

    def paid(self, first, last):
        return bool(self.one("""SELECT 1 FROM v_attendance_locks WHERE employee_id=?
            AND kind='PAYROLL' AND first_day<=? AND last_day>=?""", last, first))

    def pending(self, day, start):
        if self.one("""SELECT 1 FROM employee_leaves WHERE employee_id=? AND status='PENDING'
            AND start_date<=? AND end_date>=?""", day, day):
            yield "휴가 승인 대기"
        if self.one("""SELECT 1 FROM attendance_alerts a WHERE a.employee_id=? AND status='ACTIVE'
            AND (a.record_id IN (SELECT record_id FROM attendance_records WHERE work_date=?)
            OR a.schedule_id IN (SELECT schedule_id FROM work_schedules WHERE work_date=?)
            OR segment_start BETWEEN ? AND ?)""", day, day, start, start+86399):
            yield "미해결 근태 알림"

    def events(self,day,start):
        # Drive event lookup from this employee’s assignments, not all tags in the branch.
        return tuple(tuple(r) for r in self.db.execute("""SELECT e.event_id,e.tagged_at,e.outcome,e.clock_quality
            FROM card_assignments c CROSS JOIN attendance_events e ON e.assignment_id=c.assignment_id
            WHERE c.employee_id=? AND e.branch_id=? AND (e.outcome='REVIEW' OR e.clock_quality='SUSPECT')
            AND (e.tagged_at BETWEEN ? AND ? OR EXISTS(SELECT 1 FROM attendance_records r
                WHERE r.employee_id=c.employee_id AND r.work_date=? AND r.status<>'VOID' AND e.event_id IN (r.check_in_event_id,r.check_out_event_id)))
            AND coalesce((SELECT resolution FROM attendance_event_reviews v WHERE v.event_id=e.event_id
                AND v.resolution<>'NOTE' ORDER BY v.created_at DESC,v.rowid DESC LIMIT 1),'')
                NOT IN ('LINKED','IGNORED') ORDER BY e.tagged_at,e.event_id""",
            (self.emp,self.branch,start,start+86399,day)))

    def set_day(self, old, at, admin):
        n = self.db.execute("""UPDATE work_day_status SET confirmed_at=?,confirmed_by=?,
            revision=revision+1,updated_at=unixepoch() WHERE employee_id=? AND day_status_id=?
            AND revision=? AND confirmed_at IS ?""",
            (at,admin,self.emp,old["day_status_id"],old["revision"],old["confirmed_at"])).rowcount
        if n == 1:
            return self.one("SELECT * FROM work_day_status WHERE employee_id=? AND day_status_id=?",
                            old["day_status_id"])

    def create(self, first, end, at, admin):
        self.db.execute("""INSERT INTO weekly_attendance_confirmations
            (confirmation_id,employee_id,week_start,week_end,confirmed_at,confirmed_by)
            VALUES(?,?,?,?,?,?)""",(str(uuid4()),self.emp,first,end,at,admin))
        return self.active(first)

    def revoke(self, key, at, admin, reason):
        return self.db.execute("""UPDATE weekly_attendance_confirmations SET revoked_at=?,revoked_by=?,
            reason=? WHERE employee_id=? AND confirmation_id=? AND revoked_at IS NULL""",
            (at,admin,reason,self.emp,key)).rowcount

    @staticmethod
    def monthly(repo, first, end):
        return tuple(dict(r) for r in repo.conn.execute("""
        WITH actual AS (
          SELECT employee_id,work_date,count(*) records,
                 sum(CASE WHEN status='COMPLETED' THEN 0 ELSE 1 END) unresolved
          FROM attendance_records WHERE branch_id=? AND work_date>=? AND work_date<? AND status<>'VOID'
          GROUP BY employee_id,work_date
        ), net AS (
          SELECT r.employee_id,r.work_date,sum(a.end_at-a.start_at-a.break_seconds) seconds
          FROM attendance_records r JOIN attendance_allocations a USING(record_id)
          WHERE r.branch_id=? AND r.work_date>=? AND r.work_date<? AND r.status='COMPLETED'
          GROUP BY r.employee_id,r.work_date
        ), days AS (
          SELECT d.employee_id,count(*) confirmed_days,sum(coalesce(n.seconds,0)) confirmed_seconds
          FROM work_day_status d LEFT JOIN net n USING(employee_id,work_date)
          WHERE d.confirmed_at IS NOT NULL AND d.work_date>=? AND d.work_date<? GROUP BY d.employee_id
        ), totals AS (
          SELECT employee_id,sum(records) records,sum(unresolved) unresolved FROM actual GROUP BY employee_id
        )
        SELECT e.employee_id,e.employee_code,e.name,coalesce(t.records,0) records,
          coalesce(t.unresolved,0) unresolved,coalesce(d.confirmed_days,0) confirmed_days,
          coalesce(d.confirmed_seconds,0) confirmed_seconds FROM employees e
          LEFT JOIN totals t USING(employee_id) LEFT JOIN days d USING(employee_id)
          WHERE e.branch_id=? AND e.deleted_at IS NULL ORDER BY e.employee_code""",
          (repo.branch,first,end,repo.branch,first,end,first,end,repo.branch)))
