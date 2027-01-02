"""STEP 21.1: read-only record queries scoped to the authenticated DB branch.

The service owns transaction, validation and authorization. All filter values
are parameters; only internal allowlisted SQL sort expressions vary.
"""
from app.services.attendance_query_policy import AttendanceStatusPolicy, RECORD_SORTS


def require_read_snapshot(conn):
    if conn.execute("PRAGMA query_only").fetchone()[0] != 1 or not conn.in_transaction:
        raise RuntimeError("Attendance queries require a read-only transaction")


def employee_terms(query, *, alias="e"):
    # alias is an internal literal. NULL workplace = employee not assigned to
    # an HR workplace, not an unmatched RFID event.
    clauses, args = [], {}
    if query.employee_id is not None:
        clauses.append(f"{alias}.employee_id=:employee_id")
        args["employee_id"] = query.employee_id
    if query.keyword:
        clauses.append(f"(instr(lower({alias}.name),lower(:keyword))>0 OR "
                       f"instr(lower({alias}.employee_code),lower(:keyword))>0)")
        args["keyword"] = query.keyword
    if query.workplace_code is not None:
        clauses.append(f"{alias}.employee_id IS NOT NULL AND coalesce({alias}.workplace_code,'')=:workplace_code")
        args["workplace_code"] = query.workplace_code
    return clauses,args


def order_sql(sorts, key, descending, unique_key):
    # SQLite NULLs last for either direction; a stable unique tie-breaker.
    col = sorts[key]
    direction = "DESC" if descending else "ASC"
    return f"({col}) IS NULL, {col} {direction}, {unique_key} ASC"


def statistics_sql():
    # work_date is exactly 10 chars for classified valid rows, so suffixing
    # employee_id by work_date is injective (no delimiter collision).
    return """count(*) AS record_count,
        count(DISTINCT employee_id) AS employee_count,
        count(DISTINCT CASE WHEN query_status='COMPLETED'
             THEN employee_id || work_date END) AS work_day_count,
        coalesce(sum(query_status='COMPLETED'),0) AS completed_count,
        coalesce(sum(query_status='OPEN'),0) AS open_count,
        coalesce(sum(query_status='LONG_OPEN'),0) AS long_open_count,
        coalesce(sum(query_status='REVIEW'),0) AS review_count,
        coalesce(sum(query_status='VOID'),0) AS void_count,
        coalesce(sum(CASE WHEN query_status='COMPLETED' THEN gross_seconds ELSE 0 END),0) AS gross_seconds,
        coalesce(sum(CASE WHEN query_status='COMPLETED' THEN break_seconds ELSE 0 END),0) AS break_seconds,
        coalesce(sum(CASE WHEN query_status='COMPLETED' THEN worked_seconds ELSE 0 END),0) AS worked_seconds,
        coalesce(sum(query_status='COMPLETED' AND confirmed_at IS NOT NULL),0) AS confirmed_completed_count,
        coalesce(sum(CASE WHEN query_status='COMPLETED' AND confirmed_at IS NOT NULL
                     THEN worked_seconds ELSE 0 END),0) AS confirmed_worked_seconds"""


class AttendanceQueryRepository:
    def __init__(self, conn):
        require_read_snapshot(conn)
        self.conn = conn

    def employee_exists(self, branch_id, employee_id):
        # Soft-deleted/resigned employee history remains available.
        return self.conn.execute("SELECT 1 FROM employees WHERE branch_id=? AND employee_id=?",
                                 (branch_id,employee_id)).fetchone() is not None

    def employee_identity(self, branch_id, employee_id):
        return self.conn.execute("""SELECT employee_id,employee_code,name AS employee_name,
                workplace_code,status,deleted_at IS NOT NULL AS deleted
                FROM employees WHERE branch_id=? AND employee_id=?""",
                (branch_id,employee_id)).fetchone()

    def record_exists(self, branch_id, record_id):
        return self.conn.execute("SELECT 1 FROM attendance_records WHERE branch_id=? AND record_id=?",
                                 (branch_id,record_id)).fetchone() is not None

    def _filtered(self, branch_id, query, as_of, max_seconds, *, related_event_id=None):
        clauses,args = employee_terms(query)
        clauses.insert(0,"r.branch_id=:branch_id")
        args.update(branch_id=branch_id,as_of=as_of,max_seconds=max_seconds)
        if related_event_id is not None:
            # Explicit evidence/review references only. No employee/time guess.
            clauses.append("""(r.check_in_event_id=:related_event_id
                OR r.check_out_event_id=:related_event_id OR EXISTS(
                    SELECT 1 FROM attendance_event_reviews er
                    JOIN attendance_events ev ON ev.event_id=er.event_id AND ev.branch_id=r.branch_id
                    WHERE er.record_id=r.record_id AND er.event_id=:related_event_id))""")
            args["related_event_id"] = related_event_id
        for field,op in (("start_date",">="),("end_date","<=")):
            if (value:=getattr(query,field)) is not None:
                clauses.append(f"r.work_date{op}:{field}")
                args[field] = value
        for field,col in (("employee_name","name"),("employee_code","employee_code")):
            if (value:=getattr(query,field)):
                clauses.append(f"instr(lower(e.{col}),lower(:{field}))>0")
                args[field] = value
        # v8 view already preaggregates break records by record_id.
        # Explicit evidence joins are one-to-one and never associate current
        # card holder with a historical event. Additional break checks use
        # scalar subqueries/EXISTS, not a 1:N JOIN.
        no_break = "r.no_break_confirmed" if self.conn.execute("PRAGMA user_version").fetchone()[0] in (11, 12) else "0"
        day_join = ""
        confirmation = "r.confirmed_at,r.confirmed_by"
        if no_break != "0":
            day_join = """LEFT JOIN work_day_status ds ON ds.employee_id=r.employee_id
                         AND ds.work_date=r.work_date AND r.status='COMPLETED'"""
            confirmation = """coalesce(r.confirmed_at,ds.confirmed_at) AS confirmed_at,
                             coalesce(r.confirmed_by,ds.confirmed_by) AS confirmed_by"""
        cte = f"""WITH base AS (
            SELECT {no_break} AS no_break_confirmed,
              r.record_id,r.branch_id,b.branch_code,r.employee_id,
              e.employee_code,e.name AS employee_name,e.workplace_code,
              e.status AS employee_status,e.deleted_at IS NOT NULL AS employee_deleted,
              r.work_date,r.check_in_at,r.check_out_at,r.status AS persisted_status,
              r.review_reason,{confirmation},r.revision,
              r.check_in_event_id,r.check_out_event_id,ci.clock_quality AS check_in_clock_quality,
              co.clock_quality AS check_out_clock_quality,
              s.gross_seconds AS recorded_gross,s.break_seconds,s.worked_seconds AS recorded_worked,
              s.untimed_breaks,
              (SELECT count(*) FROM break_records br WHERE br.record_id=r.record_id) AS break_count,
              (SELECT count(*) FROM attendance_event_reviews er
                 JOIN attendance_events ev ON ev.event_id=er.event_id AND ev.branch_id=r.branch_id
                 WHERE er.record_id=r.record_id) AS review_history_count,
              CASE WHEN r.check_in_at<0 OR r.check_in_at>:as_of
                OR date(r.check_in_at,'unixepoch','+9 hours') IS NULL
                OR date(r.work_date,'+0 days') IS NOT r.work_date
                OR length(r.work_date)<>10
                OR (r.check_out_at IS NOT NULL AND (r.check_out_at<=r.check_in_at
                     OR r.check_out_at>:as_of
                     OR date(r.check_out_at,'unixepoch','+9 hours') IS NULL))
                THEN 1 ELSE 0 END AS invalid_time,
              CASE WHEN s.break_seconds<0 OR
                (r.check_out_at IS NULL AND s.break_seconds>0) OR
                (r.check_out_at IS NOT NULL AND s.break_seconds>s.gross_seconds) OR
                EXISTS(SELECT 1 FROM break_records br WHERE br.record_id=r.record_id AND
                    (br.duration_seconds<=0 OR
                    ((br.start_at IS NULL)<>(br.end_at IS NULL)) OR
                    (br.start_at IS NOT NULL AND (br.start_at<r.check_in_at
                         OR br.end_at>r.check_out_at OR br.end_at<=br.start_at
                         OR br.duration_seconds<>br.end_at-br.start_at)))) OR
                EXISTS(SELECT 1 FROM break_records x JOIN break_records y
                      ON x.record_id=y.record_id AND x.break_id<y.break_id
                      AND x.start_at<y.end_at AND y.start_at<x.end_at
                      WHERE x.record_id=r.record_id)
                THEN 1 ELSE 0 END AS invalid_break
            FROM attendance_records r {day_join}
            JOIN v_attendance_summary s ON s.record_id=r.record_id AND s.branch_id=r.branch_id
            JOIN employees e ON e.employee_id=r.employee_id AND e.branch_id=r.branch_id
            JOIN branches b ON b.branch_id=r.branch_id
            LEFT JOIN attendance_events ci ON ci.event_id=r.check_in_event_id AND ci.branch_id=r.branch_id
            LEFT JOIN attendance_events co ON co.event_id=r.check_out_event_id AND co.branch_id=r.branch_id
            WHERE {" AND ".join(clauses)}
          ), calculated AS (
            SELECT *, CASE WHEN invalid_time=0 THEN recorded_gross END AS gross_seconds,
                CASE WHEN invalid_time=0 AND invalid_break=0 THEN recorded_worked END AS worked_seconds
            FROM base
          ), reasoned AS (
            SELECT *, {AttendanceStatusPolicy.REASON_SQL} AS status_reason FROM calculated
          ), classified AS (
            SELECT *, {AttendanceStatusPolicy.STATUS_SQL} AS query_status FROM reasoned
          ), filtered AS (
            SELECT * FROM classified"""
        if query.status is not None:
            cte += " WHERE query_status=:status"
            args["status"] = str(query.status)
        cte += ") "
        return cte,args

    def page(self, branch_id, query, as_of, max_seconds):
        cte,args = self._filtered(branch_id,query,as_of,max_seconds)
        summary = self.conn.execute(cte+"SELECT "+statistics_sql()+" FROM filtered",args).fetchone()
        order = order_sql(RECORD_SORTS,query.sort_by,query.descending,"record_id")
        rows = self.conn.execute(cte+f"SELECT * FROM filtered ORDER BY {order} LIMIT :limit OFFSET :offset",
                                 args|dict(limit=query.limit,offset=query.offset)).fetchall()
        return rows,summary

    def statistics(self, branch_id, query, as_of, max_seconds):
        cte,args = self._filtered(branch_id,query,as_of,max_seconds)
        return self.conn.execute(cte+"SELECT "+statistics_sql()+" FROM filtered",args).fetchone()

    def for_event(self, branch_id, event_id, query, as_of, max_seconds):
        cte,args = self._filtered(branch_id,query,as_of,max_seconds,related_event_id=event_id)
        return self.conn.execute(cte+"SELECT * FROM filtered ORDER BY work_date DESC, record_id LIMIT :limit",
                                 args|dict(limit=query.limit)).fetchall()

    def by_employee(self, branch_id, query, as_of, max_seconds):
        cte,args = self._filtered(branch_id,query,as_of,max_seconds)
        return self.conn.execute(cte+"""SELECT employee_id,employee_code,employee_name,workplace_code,
            """+statistics_sql()+""" FROM filtered
            GROUP BY employee_id,employee_code,employee_name,workplace_code
            ORDER BY employee_code COLLATE NOCASE, employee_id""",args).fetchall()
