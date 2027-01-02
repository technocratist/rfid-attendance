"""Append-only audit persistence and allowlisted DB snapshots.

SQL identifiers originate exclusively in this static registry. All external values
are bound as SQL parameters. Private columns are compared in memory only.
"""
from dataclasses import dataclass
import json
from uuid import uuid4

from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS
from app.models.variable_schedule import VARIABLE_SHIFT_FIELDS
from app.models.work_schedule import WEEKDAY_TEMPLATE_FIELDS
from app.models.audit import AuditActor, AuditLog
from app.database.schema_versions import EMPLOYEE_SCHEMA_VERSIONS, PROFILE_SCHEMA_VERSIONS
from app.database.schema_versions import schema_version, ROLE_SCHEMA_VERSIONS


@dataclass(frozen=True)
class TargetSpec:
    pk: str
    fields: tuple[str, ...]
    private: tuple[str, ...] = ()
    join: str = ""
    scope: str = "t.branch_id"


def spec(pk, fields, private="", join="", scope="t.branch_id"):
    return TargetSpec(pk, tuple(fields.split()), tuple(private.split()), join, scope)


# Only known business fields may be persisted. Explicitly private values can
# be compared to report which fields changed, never persisted as values.
TARGETS = {
    "employees": spec("employee_id", "employee_code hired_on resigned_on status", "name phone"),
    "rfid_cards": spec("card_id", "status", "uid card_number"),
    "card_assignments": spec("assignment_id", "card_id employee_id assigned_at returned_at assigned_by returned_by", "return_reason"),
    "attendance_records": spec("record_id", "employee_id work_date check_in_at check_out_at check_in_event_id check_out_event_id status confirmed_at confirmed_by revision", "review_reason"),
    "attendance_event_reviews": spec("review_id", "event_id record_id admin_id resolution", "reason",
        "JOIN attendance_events p ON p.event_id=t.event_id", "p.branch_id"),
    "break_records": spec("break_id", "record_id start_at end_at duration_seconds source", "",
        "JOIN attendance_records p ON p.record_id=t.record_id", "p.branch_id"),
    "employment_terms": spec("term_id", "employee_id effective_from effective_to hourly_wage_krw schedule_type weekly_contract_seconds weekly_contract_days normal_worker_days_per_week week_start_weekday weekly_rest_weekday", "note",
        "JOIN employees p ON p.employee_id=t.employee_id", "p.branch_id"),
    "work_schedules": spec("schedule_id", "employee_id work_date start_at end_at planned_break_seconds contracted_seconds schedule_kind status", "note",
        "JOIN employees p ON p.employee_id=t.employee_id", "p.branch_id"),
    "work_day_status": spec("day_status_id", "employee_id work_date day_type attendance_status counts_as_attended reviewed_at reviewed_by", "reason",
        "JOIN employees p ON p.employee_id=t.employee_id", "p.branch_id"),
    "weekly_allowances": spec("allowance_id", "employee_id week_start week_end rest_date revision avg_contract_seconds contracted_days attended_days eligibility paid_seconds hourly_wage_krw amount_krw rule_version", "input_snapshot_json reason",
        "JOIN employees p ON p.employee_id=t.employee_id", "p.branch_id"),
    "payroll": spec("payroll_id", "employee_id period_start period_end revision supersedes_payroll_id status calc_rule_version gross_amount_krw deduction_amount_krw net_amount_krw finalized_at finalized_by", "input_snapshot_json"),
    "payroll_items": spec("item_id", "payroll_id item_type category source_record_id source_allowance_id units_seconds hourly_wage_krw rate_basis_points amount_krw", "description calculation_json",
        "JOIN payroll p ON p.payroll_id=t.payroll_id", "p.branch_id"),
    "devices": spec("device_id", "device_code is_active", "name"),
    "admin_users": spec("admin_id", "is_active", "username display_name password_hash", scope="NULL"),
    "branches": spec("branch_id", "branch_code timezone currency", "name"),
}
V9_TARGETS = {
    "work_schedule_substitutions": spec("substitution_id", "original_schedule_id replacement_schedule_id status created_at created_by cancelled_at cancelled_by", "reason",
        "JOIN work_schedules s ON s.schedule_id=t.original_schedule_id JOIN employees p ON p.employee_id=s.employee_id", "p.branch_id"),
}
NUMERIC_SETTINGS = {"duplicate_window_seconds", "review_session_max_seconds", "backup_retention_days"}
OTHER_SETTINGS = {"timezone", "sync_enabled"}
CLOCK_REASONS = {"CLOCK_REVERSED", "CLOCK_REVERSED_DB", "CLOCK_DRIFT", "MONOTONIC_REVERSED", "BEFORE_PREVIOUS_END"}
REDACTED = "[REDACTED]"


@dataclass(frozen=True, repr=False)
class Snapshot:
    public: dict
    private: dict


class AuditRepository:
    def __init__(self, conn):
        self.conn = conn

    def branch_exists(self, branch_id):
        return self.conn.execute("SELECT 1 FROM branches WHERE branch_id=?", (branch_id,)).fetchone() is not None

    def active_admin(self, admin_id):
        return self.conn.execute("SELECT 1 FROM admin_users WHERE admin_id=? AND is_active=1", (admin_id,)).fetchone() is not None

    def snapshot(self, branch_id, table, target_id):
        if table == "app_settings":
            return self._setting_snapshot(branch_id, target_id)
        rule = TARGETS.get(table)
        if rule is None and schema_version(self.conn)>=9:
            rule = V9_TARGETS.get(table)
        if rule is None:
            raise ValueError("Unsupported audit target table")
        if table == "admin_users" and schema_version(self.conn) in ROLE_SCHEMA_VERSIONS:
            rule = spec("admin_id", "is_active role deleted_at deleted_by",
                        "username display_name password_hash", scope="NULL")
        if table == "employees" and schema_version(self.conn) in EMPLOYEE_SCHEMA_VERSIONS:
            rule = spec("employee_id", "hired_on resigned_on status", "employee_code name phone position")
            if schema_version(self.conn) in PROFILE_SCHEMA_VERSIONS:
                rule = spec("employee_id", "hired_on resigned_on status workplace_code deleted_at deleted_by",
                            "employee_code name phone position")
        if table == "employment_terms" and schema_version(self.conn) >= 5:
            rule = TargetSpec(rule.pk, rule.fields + ("daily_scheduled_seconds", "daily_break_seconds", "conditions_confirmed"),
                              rule.private, rule.join, rule.scope)
        if table == "employment_terms" and schema_version(self.conn) >= 6:
            rule = TargetSpec(rule.pk, rule.fields + SCHEDULE_DETAIL_FIELDS, rule.private, rule.join, rule.scope)
        if table == "work_schedules" and schema_version(self.conn) >= 9:
            rule = TargetSpec(rule.pk,rule.fields+("term_id","source","break_start_at","break_end_at","revision"),rule.private,rule.join,rule.scope)
        if table == "work_schedule_substitutions" and schema_version(self.conn) >= 10:
            rule = TargetSpec(rule.pk, rule.fields + ("workplace_code", "reason_code", "previous_substitution_id"),
                              rule.private + ("cancel_reason",), rule.join, rule.scope)
        if table in ("attendance_records","work_day_status") and schema_version(self.conn) in (11, 12):
            extra = (("missing_checkout","no_break_confirmed","entry_source") if table=="attendance_records"
                     else ("late_seconds","early_leave_seconds","leave_type","confirmed_at","confirmed_by","revision"))
            rule = TargetSpec(rule.pk,rule.fields+extra,rule.private,rule.join,rule.scope)
        cols = rule.fields + rule.private
        select = ", ".join("t." + field for field in cols)
        # rule, table and field names are all from the static registry above.
        row = self.conn.execute(
            f"SELECT {select}, {rule.scope} AS audit_scope FROM {table} t {rule.join} WHERE t.{rule.pk}=?",
            (target_id,),
        ).fetchone()
        if row is None:
            return None
        if rule.scope != "NULL" and row["audit_scope"] != branch_id:
            raise ValueError("Audit target belongs to a different branch")
        public = {k: row[k] for k in rule.fields}
        if table=="attendance_records" and schema_version(self.conn) in (11, 12):
            public["breaks"] = [dict(r) for r in self.conn.execute(
                "SELECT break_id,start_at,end_at,duration_seconds,source FROM break_records WHERE record_id=? ORDER BY start_at,break_id",(target_id,))]
        if table == "employment_terms" and schema_version(self.conn) >= 7:
            public["variable_shifts"] = [dict(r) for r in self.conn.execute(
                "SELECT " + ",".join(VARIABLE_SHIFT_FIELDS) + " FROM employment_variable_shifts WHERE term_id=? ORDER BY work_date",
                (target_id,))]
        if table == "employment_terms" and schema_version(self.conn) >= 9:
            public["weekday_templates"] = [dict(r) for r in self.conn.execute(
                "SELECT " + ",".join(WEEKDAY_TEMPLATE_FIELDS) + " FROM work_schedule_templates WHERE term_id=? ORDER BY weekday", (target_id,))]
        return Snapshot(public, {k: row[k] for k in rule.private})

    def _setting_snapshot(self, branch_id, key):
        is_clock = key.startswith("clock_hold:")
        if is_clock:
            device_id = key.removeprefix("clock_hold:")
            device = self.conn.execute("SELECT branch_id FROM devices WHERE device_id=?", (device_id,)).fetchone()
            if device is None or device["branch_id"] != branch_id:
                raise ValueError("Clock hold target does not belong to branch")
        elif key not in NUMERIC_SETTINGS | OTHER_SETTINGS:
            raise ValueError("Unsupported audit setting key")
        row = self.conn.execute("SELECT value_json, note FROM app_settings WHERE setting_key=?", (key,)).fetchone()
        if row is None:
            return None
        value = json.loads(row["value_json"])
        safe = REDACTED
        if key in NUMERIC_SETTINGS and type(value) is int:
            safe = value
        elif key == "timezone" and value == "Asia/Seoul":
            safe = value
        elif key == "sync_enabled" and type(value) is bool:
            safe = value
        elif is_clock and isinstance(value,str) and value in CLOCK_REASONS:
            safe = value
        public = {"hold" if is_clock else "value": safe}
        # Track a change even when both old/new values are redacted. Notes and
        # arbitrary JSON are never copied to audit rows.
        return Snapshot(public, {"value_json": row["value_json"], "note": row["note"]})

    def append(self, *, branch_id, actor: AuditActor, action, table, target_id,
               before, after, reason):
        """Caller must have an active write transaction. No commits here."""
        if not self.conn.in_transaction:
            raise RuntimeError("Audit insert requires an active transaction")
        audit_id = str(uuid4())
        def encode(snapshot):
            return None if snapshot is None else json.dumps(snapshot, ensure_ascii=False, sort_keys=True, allow_nan=False)
        self.conn.execute("""
            INSERT INTO audit_logs(audit_id,branch_id,admin_id,actor_type,action,
              target_table,target_id,before_json,after_json,reason)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (audit_id,branch_id,actor.admin_id,actor.actor_type,action,table,target_id,
              encode(before),encode(after),reason))
        return audit_id

    def list(self, branch_id, *, target_table=None, target_id=None, action=None,
             admin_id=None, actor_type=None, start_at=None, end_at=None, limit=100, offset=0,
             target_tables=None, admin_search=None, employee_id=None, reason=None):
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be 1..500")
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be nonnegative")
        if any(v is not None and type(v) is not int for v in (start_at,end_at)):
            raise ValueError("Audit time filters must be Unix seconds")
        if start_at is not None and end_at is not None and end_at <= start_at:
            raise ValueError("Invalid time range")
        clauses = ["branch_id=?"]
        params = [branch_id]
        for column, op, value in (
            ("target_table","=",target_table),("target_id","=",target_id),
            ("action","=",action),("reason","=",reason),("admin_id","=",admin_id),("actor_type","=",actor_type),
            ("created_at",">=",start_at),("created_at","<",end_at),
        ):
            if value is not None:
                clauses.append(f"{column}{op}?")
                params.append(value)
        if target_tables is not None:
            if (not isinstance(target_tables, (tuple, list)) or not target_tables
                    or len(target_tables) > 50
                    or any(not isinstance(t, str) or not t for t in target_tables)):
                raise ValueError("Invalid audit categories")
            clauses.append("target_table IN (" + ",".join("?" for _ in target_tables) + ")")
            params.extend(target_tables)
        if employee_id is not None:
            if not isinstance(employee_id, str) or not 1 <= len(employee_id) <= 128:
                raise ValueError("Invalid employee audit scope")
            # Match stable IDs, not names or arbitrary JSON. Contract events
            # use term IDs, so include only this employee's terms in this branch.
            clauses.append("""((target_table='employees' AND target_id=?) OR
                (target_table='employment_terms' AND EXISTS (
                    SELECT 1 FROM employment_terms t JOIN employees e
                      ON e.employee_id=t.employee_id
                    WHERE t.term_id=audit_logs.target_id AND e.employee_id=?
                      AND e.branch_id=audit_logs.branch_id)) OR
                (target_table='card_assignments' AND EXISTS (
                    SELECT 1 FROM card_assignments a WHERE a.assignment_id=audit_logs.target_id
                    AND a.branch_id=audit_logs.branch_id AND a.employee_id=?)) OR
                (target_table='work_schedules' AND EXISTS (
                    SELECT 1 FROM work_schedules s JOIN employees e ON e.employee_id=s.employee_id
                    WHERE s.schedule_id=audit_logs.target_id AND e.branch_id=audit_logs.branch_id
                    AND e.employee_id=?)) OR
                (target_table='work_day_status' AND EXISTS (
                    SELECT 1 FROM work_day_status d JOIN employees e ON e.employee_id=d.employee_id
                    WHERE d.day_status_id=audit_logs.target_id AND e.branch_id=audit_logs.branch_id
                    AND e.employee_id=?)))""")
            params.extend((employee_id,) * 5)
            if schema_version(self.conn) >= 9:
                clauses[-1] = "(" + clauses[-1] + """ OR
                    (target_table='work_schedule_substitutions' AND EXISTS (
                        SELECT 1 FROM work_schedule_substitutions l
                        JOIN work_schedules o ON o.schedule_id=l.original_schedule_id
                        JOIN work_schedules r ON r.schedule_id=l.replacement_schedule_id
                        JOIN employees a ON a.employee_id=o.employee_id
                        JOIN employees b ON b.employee_id=r.employee_id
                        WHERE l.substitution_id=audit_logs.target_id AND a.branch_id=audit_logs.branch_id
                        AND b.branch_id=audit_logs.branch_id AND ? IN (o.employee_id,r.employee_id))))"""
                params.append(employee_id)
            if schema_version(self.conn) in (11, 12):
                clauses[-1] = "(" + clauses[-1] + """ OR
                 (target_table IN ('attendance_records','attendance_allocations') AND EXISTS(
                  SELECT 1 FROM attendance_records r WHERE r.record_id=audit_logs.target_id AND
                  r.branch_id=audit_logs.branch_id AND r.employee_id=?)) OR
                 (target_table='employee_leaves' AND EXISTS(SELECT 1 FROM employee_leaves l
                  WHERE l.leave_id=audit_logs.target_id AND l.employee_id=?)) OR
                 (target_table='weekly_attendance_confirmations' AND EXISTS(
                  SELECT 1 FROM weekly_attendance_confirmations w WHERE w.confirmation_id=audit_logs.target_id
                  AND w.employee_id=?)) OR (target_table='attendance_event_reviews' AND EXISTS(
                  SELECT 1 FROM attendance_event_reviews v JOIN attendance_events e USING(event_id)
                  JOIN card_assignments c USING(assignment_id) WHERE v.review_id=audit_logs.target_id
                  AND e.branch_id=audit_logs.branch_id AND c.employee_id=?)))"""
                params.extend([employee_id]*4)
        if admin_search is not None:
            if not isinstance(admin_search, str) or not 1 <= len(admin_search) <= 100:
                raise ValueError("Invalid administrator search")
            # Literal substring search, not LIKE: '%' and '_' are not wildcards.
            # Include the target account for failed/locked SYSTEM events and
            # account changes. Do not confuse business target IDs with admin IDs.
            clauses.append("""EXISTS (
                SELECT 1 FROM admin_users a
                WHERE (a.admin_id=audit_logs.admin_id OR
                       (audit_logs.target_table IN ('admin_auth','admin_users')
                        AND a.admin_id=audit_logs.target_id))
                  AND (instr(lower(a.username),lower(?))>0
                       OR instr(lower(a.display_name),lower(?))>0)
            )""")
            params.extend((admin_search, admin_search))
        params.extend((limit,offset))
        rows = self.conn.execute(
            "SELECT audit_id,branch_id,admin_id,actor_type,action,target_table,target_id,before_json,after_json,reason,created_at "
            "FROM audit_logs WHERE " + " AND ".join(clauses) +
            " ORDER BY created_at DESC,audit_id DESC LIMIT ? OFFSET ?", params
        ).fetchall()
        return [AuditLog(**dict(row)) for row in rows]

    def account_labels(self, admin_ids):
        """Current public identities, including soft-deleted accounts; no hashes."""
        ids = tuple(dict.fromkeys(i for i in admin_ids if i is not None))
        if not ids:
            return {}
        if len(ids) > 500 or any(not isinstance(i, str) for i in ids):
            raise ValueError("Invalid account lookup")
        rows = self.conn.execute(
            "SELECT admin_id,username,display_name,deleted_at FROM admin_users "
            "WHERE admin_id IN (" + ",".join("?" for _ in ids) + ")", ids)
        return {row["admin_id"]: (row["username"], row["display_name"], row["deleted_at"])
                for row in rows}
