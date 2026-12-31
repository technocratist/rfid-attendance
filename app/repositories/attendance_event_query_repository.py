"""STEP 21.1 event read model; independent of the append-only event writer."""
from app.repositories.attendance_query_repository import employee_terms, order_sql, require_read_snapshot
from app.services.attendance_query_policy import EVENT_SORTS, tag_boundary

# Raw/normalized input never travels out in list SQL. An invalid short input
# must not accidentally be revealed by suffix masking.
EVENT_FIELDS = """ev.event_id,ev.branch_id,b.branch_code,ev.device_id,d.device_code,d.name AS device_name,
    ev.assignment_id,e.employee_id,e.employee_code,e.name AS employee_name,e.workplace_code,
    e.deleted_at IS NOT NULL AS employee_deleted,
    CASE WHEN ev.normalized_uid IS NOT NULL AND length(ev.normalized_uid) BETWEEN 5 AND 128
       AND ev.normalized_uid NOT GLOB '*[^0-9A-F]*'
       THEN '****'||substr(ev.normalized_uid,-4) ELSE '****' END AS uid_masked,
    ev.tagged_at,ev.created_at,ev.outcome,ev.reason,ev.input_source,ev.clock_quality,
    coalesce((SELECT record_id FROM attendance_records r
          WHERE r.check_in_event_id=ev.event_id AND r.branch_id=ev.branch_id),
        (SELECT record_id FROM attendance_records r
          WHERE r.check_out_event_id=ev.event_id AND r.branch_id=ev.branch_id)) AS record_id,
    (SELECT count(*) FROM attendance_event_reviews er WHERE er.event_id=ev.event_id
        AND (er.record_id IS NULL OR EXISTS(SELECT 1 FROM attendance_records r
            WHERE r.record_id=er.record_id AND r.branch_id=ev.branch_id))) AS review_history_count"""

EVENT_FROM = """ FROM attendance_events ev
    JOIN branches b ON b.branch_id=ev.branch_id
    JOIN devices d ON d.device_id=ev.device_id AND d.branch_id=ev.branch_id
    LEFT JOIN card_assignments a ON a.assignment_id=ev.assignment_id AND a.branch_id=ev.branch_id
    LEFT JOIN employees e ON e.employee_id=a.employee_id AND e.branch_id=ev.branch_id """


class AttendanceEventQueryRepository:
    def __init__(self, conn):
        require_read_snapshot(conn)
        self.conn = conn

    def page(self, branch_id, query):
        clauses,args = employee_terms(query)
        clauses.insert(0,"ev.branch_id=:branch_id")
        args["branch_id"] = branch_id
        if query.record_id is not None:
            clauses.append("""EXISTS(SELECT 1 FROM attendance_records r
                WHERE r.branch_id=ev.branch_id AND r.record_id=:record_id
                AND (r.check_in_event_id=ev.event_id OR r.check_out_event_id=ev.event_id
                     OR EXISTS(SELECT 1 FROM attendance_event_reviews er
                         WHERE er.record_id=r.record_id AND er.event_id=ev.event_id)))""")
            args["record_id"] = query.record_id
        if not query.include_success:
            clauses.append("ev.outcome NOT IN ('CHECK_IN','CHECK_OUT')")
        for key in ("outcome","device_id","input_source","clock_quality"):
            if (value:=getattr(query,key)) is not None:
                clauses.append(f"ev.{key}=:{key}")
                args[key] = value
        for key,op,is_end in (("start_date",">=",False),("end_date","<",True)):
            if (value:=getattr(query,key)) is not None:
                clauses.append(f"ev.tagged_at{op}:{key}")
                args[key] = tag_boundary(value,inclusive_end=is_end)
        if query.reason is not None:
            clauses.append("instr(';'||coalesce(ev.reason,'')||';',';'||:reason||';')>0")
            args["reason"] = query.reason
        cte = "WITH events AS (SELECT "+EVENT_FIELDS+EVENT_FROM+" WHERE "+" AND ".join(clauses)+") "
        where = "" if query.has_review is None else (
            " WHERE review_history_count>0" if query.has_review else " WHERE review_history_count=0")
        total = self.conn.execute(cte+"SELECT count(*) FROM events"+where,args).fetchone()[0]
        order = order_sql(EVENT_SORTS,query.sort_by,query.descending,"event_id")
        rows = self.conn.execute(cte+"SELECT * FROM events"+where+
            f" ORDER BY {order} LIMIT :limit OFFSET :offset",
            args|dict(limit=query.limit,offset=query.offset)).fetchall()
        return rows,total

    def detail(self, branch_id, event_id):
        return self.conn.execute("SELECT "+EVENT_FIELDS+EVENT_FROM+
            " WHERE ev.branch_id=? AND ev.event_id=?",(branch_id,event_id)).fetchone()

    def raw_uid(self, branch_id, event_id):
        """Trusted service must authorize explicit SUPER_ADMIN reveal first."""
        return self.conn.execute("SELECT raw_uid,normalized_uid FROM attendance_events "
            "WHERE branch_id=? AND event_id=?",(branch_id,event_id)).fetchone()

    def linked_records(self, branch_id, event_id):
        return tuple(row[0] for row in self.conn.execute("""
            SELECT r.record_id FROM attendance_records r JOIN attendance_events ev
              ON ev.branch_id=r.branch_id AND ev.event_id=?
              WHERE r.branch_id=? AND (r.check_in_event_id=ev.event_id OR r.check_out_event_id=ev.event_id)
            UNION
            SELECT r.record_id FROM attendance_event_reviews er
              JOIN attendance_events ev ON ev.event_id=er.event_id
              JOIN attendance_records r ON r.record_id=er.record_id AND r.branch_id=ev.branch_id
              WHERE ev.branch_id=? AND ev.event_id=?
            ORDER BY record_id""",(event_id,branch_id,branch_id,event_id)))

    def review_history(self, branch_id, event_id, *, limit=100):
        """Latest explicit review rows; never select private free-text reason."""
        return self.conn.execute("""
            SELECT er.review_id,er.record_id,er.resolution,er.created_at
            FROM attendance_event_reviews er
            JOIN attendance_events ev ON ev.event_id=er.event_id
            WHERE ev.branch_id=? AND ev.event_id=?
              AND (er.record_id IS NULL OR EXISTS(SELECT 1 FROM attendance_records r
                    WHERE r.record_id=er.record_id AND r.branch_id=ev.branch_id))
            ORDER BY er.created_at DESC,er.review_id ASC LIMIT ?
            """,(branch_id,event_id,limit)).fetchall()
