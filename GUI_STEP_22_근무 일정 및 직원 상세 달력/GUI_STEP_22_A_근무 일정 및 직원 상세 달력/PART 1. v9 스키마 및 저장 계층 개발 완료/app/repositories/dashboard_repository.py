"""Read-only branch-scoped aggregate query; no DDL, changes, or commits."""
from app.database.schema_versions import PROFILE_SCHEMA_VERSIONS
from app.database.schema_versions import schema_version
from app.models.dashboard import DashboardSummary, kst_day_bounds


class DashboardRepository:
    def __init__(self, conn):
        self.conn = conn

    def summary(self, branch_id: str, as_of: int, maximum: int) -> DashboardSummary:
        if type(maximum) is not int or maximum <= 0:
            raise ValueError("Invalid session threshold")
        day = kst_day_bounds(as_of)
        # Each subquery is correlated only to the authenticated branch.
        # DISTINCT is intentional: multiple shifts on the same civil day count
        # one employee, including checkouts from yesterday's overnight shift.
        visible = " AND e.deleted_at IS NULL" if schema_version(self.conn) in PROFILE_SCHEMA_VERSIONS else ""
        row = self.conn.execute(f"""
            SELECT b.branch_code, b.name,
              (SELECT count(*) FROM employees e
               WHERE e.branch_id=b.branch_id{visible}) AS total_employees,
              (SELECT count(*) FROM employees e
               WHERE e.branch_id=b.branch_id{visible} AND e.status='ACTIVE'
                 AND e.hired_on<=:today AND (e.resigned_on IS NULL OR e.resigned_on>=:today)) AS active_employees,
              (SELECT count(DISTINCT r.employee_id) FROM attendance_records r
               WHERE r.branch_id=b.branch_id AND r.status<>'VOID'
                 AND r.check_in_at>=:start AND r.check_in_at<:end AND r.check_in_at<=:now) AS check_in_today,
              (SELECT count(DISTINCT r.employee_id) FROM attendance_records r
               WHERE r.branch_id=b.branch_id AND r.status<>'VOID'
                 AND r.check_out_at>=:start AND r.check_out_at<:end AND r.check_out_at<=:now) AS check_out_today,
              (SELECT count(DISTINCT r.employee_id) FROM attendance_records r
               WHERE r.branch_id=b.branch_id AND r.status='OPEN' AND r.check_out_at IS NULL
                 AND r.check_in_at<=:now AND r.check_in_at>=:oldest) AS working_now,
              (SELECT count(*) FROM attendance_records r
               WHERE r.branch_id=b.branch_id AND r.status='REVIEW') AS review_records,
              (SELECT count(*) FROM attendance_records r
               WHERE r.branch_id=b.branch_id AND r.status='OPEN' AND r.check_out_at IS NULL
                 AND (r.check_in_at<:oldest OR r.check_in_at>:now)) AS abnormal_open_records,
              (SELECT count(*) FROM attendance_events e
               WHERE e.branch_id=b.branch_id AND e.input_source='HID' AND e.outcome='REVIEW'
                 AND NOT EXISTS (SELECT 1 FROM attendance_event_reviews v
                                 WHERE v.event_id=e.event_id)) AS unreviewed_events
            FROM branches b WHERE b.branch_id=:branch
        """, {"branch": branch_id, "now": as_of, "today": day.date,
              "start": day.start, "end": day.end, "oldest": as_of - maximum}).fetchone()
        if row is None:
            raise ValueError("Branch not found")
        return DashboardSummary(
            branch_code=row["branch_code"], branch_name=row["name"], as_of=as_of,
            total_employees=row["total_employees"], active_employees=row["active_employees"],
            check_in_today=row["check_in_today"], check_out_today=row["check_out_today"],
            working_now=row["working_now"], review_records=row["review_records"],
            abnormal_open_records=row["abnormal_open_records"], unreviewed_events=row["unreviewed_events"],
        )
