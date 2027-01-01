"""STEP 23. Epoch seconds, local work dates and half-open intervals."""
import re

COLUMNS = {
    "attendance_records": {
        "missing_checkout": "INTEGER NOT NULL DEFAULT 0 CHECK(missing_checkout IN (0,1) AND (missing_checkout=0 OR (status='REVIEW' AND check_out_at IS NULL)))",
        "no_break_confirmed": "INTEGER NOT NULL DEFAULT 0 CHECK(no_break_confirmed IN (0,1) AND (no_break_confirmed=0 OR check_out_at IS NOT NULL))",
        "entry_source": "TEXT NOT NULL DEFAULT 'LEGACY' CHECK(entry_source IN ('LEGACY','RFID','MANUAL'))",
    },
    "work_day_status": {
        "late_seconds": "INTEGER CHECK(late_seconds>=0)",
        "early_leave_seconds": "INTEGER CHECK(early_leave_seconds>=0)",
        "leave_type": "TEXT",
        "confirmed_at": "INTEGER",
        "confirmed_by": "TEXT REFERENCES admin_users(admin_id) CHECK((confirmed_at IS NULL)=(confirmed_by IS NULL) AND (confirmed_at IS NULL OR attendance_status NOT IN ('PENDING','REVIEW')))",
        "revision": "INTEGER NOT NULL DEFAULT 1 CHECK(revision>0)",
    }
}
DDL = [f"ALTER TABLE {table} ADD COLUMN {name} {spec}"
       for table, fields in COLUMNS.items() for name,spec in fields.items()]
DDL += [
    "DROP INDEX uq_employee_open_session",
    "DROP TRIGGER attendance_no_overlap_insert",
    "DROP TRIGGER attendance_no_overlap_update",
    """CREATE UNIQUE INDEX uq_employee_open_session ON attendance_records(employee_id)
       WHERE check_out_at IS NULL AND status<>'VOID' AND missing_checkout=0""",
    """CREATE TABLE attendance_corrections(
       correction_id TEXT PRIMARY KEY,record_id TEXT NOT NULL REFERENCES attendance_records(record_id),
       revision INTEGER NOT NULL CHECK(revision>0), action TEXT NOT NULL,
       before_json TEXT CHECK(json_valid(before_json) OR before_json IS NULL),
       after_json TEXT NOT NULL CHECK(json_valid(after_json)),
       reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 500),
       admin_id TEXT NOT NULL REFERENCES admin_users(admin_id),created_at INTEGER NOT NULL DEFAULT(unixepoch()),
       UNIQUE(record_id,revision)) STRICT""",
    """CREATE TABLE employee_leaves(
       leave_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
       start_date TEXT NOT NULL,end_date TEXT NOT NULL CHECK(end_date>=start_date),
       leave_type TEXT NOT NULL CHECK(length(trim(leave_type))>0),
       status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','CANCELLED')),
       counts_as_attended INTEGER CHECK(counts_as_attended IN (0,1)),
       reason TEXT,created_by TEXT NOT NULL REFERENCES admin_users(admin_id),created_at INTEGER NOT NULL DEFAULT(unixepoch()),
       revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
       CHECK(date(start_date,'+0 days') IS start_date AND date(end_date,'+0 days') IS end_date)) STRICT""",
    "CREATE INDEX ix_leave_period ON employee_leaves(employee_id,start_date,end_date)",
    """CREATE TABLE attendance_allocations(
       allocation_id TEXT PRIMARY KEY, record_id TEXT NOT NULL REFERENCES attendance_records(record_id),
       schedule_id TEXT NOT NULL REFERENCES work_schedules(schedule_id),
       kind TEXT NOT NULL CHECK(kind IN ('NORMAL','EXTRA','SUBSTITUTE')),
       start_at INTEGER NOT NULL,end_at INTEGER NOT NULL CHECK(end_at>start_at),
       break_seconds INTEGER NOT NULL DEFAULT 0 CHECK(break_seconds BETWEEN 0 AND end_at-start_at),
       created_by TEXT NOT NULL REFERENCES admin_users(admin_id),created_at INTEGER NOT NULL DEFAULT(unixepoch()),
       UNIQUE(record_id,start_at)) STRICT""",
    "CREATE INDEX ix_allocation_schedule ON attendance_allocations(schedule_id)",
    """CREATE TABLE weekly_attendance_confirmations(
       confirmation_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
       week_start TEXT NOT NULL,week_end TEXT NOT NULL,
       confirmed_at INTEGER NOT NULL,confirmed_by TEXT NOT NULL REFERENCES admin_users(admin_id),
       revoked_at INTEGER,revoked_by TEXT REFERENCES admin_users(admin_id),reason TEXT,
       CHECK(date(week_start,'+0 days') IS week_start AND date(week_start,'+7 days') IS week_end),
       CHECK((revoked_at IS NULL)=(revoked_by IS NULL) AND (revoked_at IS NULL OR length(trim(coalesce(reason,'')))>0))) STRICT""",
    """CREATE UNIQUE INDEX uq_week_current ON weekly_attendance_confirmations(employee_id,week_start)
       WHERE revoked_at IS NULL""",
    """CREATE TABLE attendance_alerts(
       alert_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
       schedule_id TEXT REFERENCES work_schedules(schedule_id),record_id TEXT REFERENCES attendance_records(record_id),
       event_type TEXT NOT NULL,segment_start INTEGER NOT NULL,detected_at INTEGER NOT NULL,
       status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','RESOLVED','CANCELLED')),
       resolved_at INTEGER,revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
       CHECK((status='ACTIVE')=(resolved_at IS NULL)), CHECK(schedule_id IS NOT NULL OR record_id IS NOT NULL)) STRICT""",
    """CREATE UNIQUE INDEX uq_attendance_alert_live ON attendance_alerts(employee_id,event_type,
       coalesce(schedule_id,''),segment_start) WHERE status='ACTIVE'""",
    """CREATE VIEW v_attendance_locks AS
       SELECT employee_id,work_date AS first_day,work_date AS last_day,'DAY' AS kind
       FROM work_day_status WHERE confirmed_at IS NOT NULL
       UNION ALL SELECT employee_id,week_start,date(week_end,'-1 day'),'WEEK'
       FROM weekly_attendance_confirmations WHERE revoked_at IS NULL
       UNION ALL SELECT employee_id,period_start,date(period_end,'-1 day'),'PAYROLL'
       FROM payroll WHERE status='FINAL'""",
]


def guard(name, event, table, condition, message):
    DDL.append(f"""CREATE TRIGGER {name} BEFORE {event} ON {table}
        WHEN {condition} BEGIN SELECT RAISE(ABORT,'{message}'); END""")


def end(row):
    # An explicitly detached review reserves its known check-in instant only.
    return (f"CASE WHEN {row}.missing_checkout=1 THEN {row}.check_in_at+1 "
            f"ELSE coalesce({row}.check_out_at,9223372036854775807) END")


for op in ("INSERT","UPDATE"):
    exclude = "AND r.record_id<>OLD.record_id" if op=="UPDATE" else ""
    guard("attendance_no_overlap_"+op.lower(),op,"attendance_records",
          f"""NEW.status<>'VOID' AND EXISTS(SELECT 1 FROM attendance_records r
          WHERE r.employee_id=NEW.employee_id AND r.status<>'VOID' {exclude}
          AND NEW.check_in_at<{end('r')} AND r.check_in_at<{end('NEW')})""",
          "employee attendance sessions overlap")
    guard("tr_v11_break_"+op,op,"break_records",
          "EXISTS(SELECT 1 FROM attendance_records WHERE record_id=NEW.record_id AND no_break_confirmed=1)",
          "clear no-break confirmation first")
    different = "AND a.allocation_id<>OLD.allocation_id" if op=="UPDATE" else ""
    guard("tr_v11_allocation_"+op,op,"attendance_allocations",f"""
          NOT EXISTS(SELECT 1 FROM attendance_records r JOIN work_schedules s ON s.employee_id=r.employee_id
            WHERE r.record_id=NEW.record_id AND s.schedule_id=NEW.schedule_id AND s.status='PLANNED'
            AND r.status='COMPLETED' AND NEW.start_at>=r.check_in_at AND NEW.end_at<=r.check_out_at)
          OR EXISTS(SELECT 1 FROM attendance_allocations a WHERE a.record_id=NEW.record_id {different}
             AND a.start_at<NEW.end_at AND a.end_at>NEW.start_at)""","invalid allocation")
for op in ("UPDATE","DELETE"):
    guard("tr_v11_history_"+op,op,"attendance_corrections","1","immutable correction")
guard("tr_v11_evidence","UPDATE","attendance_records","""OLD.record_id<>NEW.record_id
      OR OLD.entry_source<>NEW.entry_source OR OLD.check_in_event_id IS NOT NEW.check_in_event_id
      OR (OLD.check_out_event_id IS NOT NULL AND OLD.check_out_event_id IS NOT NEW.check_out_event_id)
      OR (NEW.no_break_confirmed=1 AND EXISTS(SELECT 1 FROM break_records WHERE record_id=OLD.record_id))
      OR (OLD.confirmed_at IS NOT NULL AND (OLD.no_break_confirmed<>NEW.no_break_confirmed
        OR OLD.missing_checkout<>NEW.missing_checkout))""","immutable evidence or inconsistent break")
guard("tr_v11_week_overlap","INSERT","weekly_attendance_confirmations","""EXISTS(
      SELECT 1 FROM weekly_attendance_confirmations WHERE employee_id=NEW.employee_id
      AND revoked_at IS NULL AND week_start<NEW.week_end AND week_end>NEW.week_start)""","week already confirmed")
guard("tr_v11_week_delete","DELETE","weekly_attendance_confirmations","1","revoke week first")
guard("tr_v11_week_update","UPDATE","weekly_attendance_confirmations","""OLD.revoked_at IS NOT NULL
      OR NEW.revoked_at IS NULL OR OLD.employee_id<>NEW.employee_id OR OLD.week_start<>NEW.week_start
      OR OLD.week_end<>NEW.week_end OR OLD.confirmed_at<>NEW.confirmed_at OR OLD.confirmed_by<>NEW.confirmed_by
      OR OLD.confirmation_id<>NEW.confirmation_id""","invalid week revocation")


def locked(table,x):
    if table in ("break_records","attendance_allocations"):
        return f"""EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id={x}.record_id
          AND (r.confirmed_at IS NOT NULL OR {locked('attendance_records','r')}))"""
    if table=="work_schedule_substitutions":
        return f"""EXISTS(SELECT 1 FROM work_schedules s WHERE s.schedule_id IN
            ({x}.original_schedule_id,{x}.replacement_schedule_id) AND {locked('work_schedules','s')})"""
    first=last=f"{x}.work_date"
    extra=""
    schedule_check=""
    if table=="employee_leaves":
        first,last=f"{x}.start_date",f"{x}.end_date"
    elif table=="weekly_attendance_confirmations":
        first,last=f"{x}.week_start",f"date({x}.week_end,'-1 day')"
        extra="AND l.kind='PAYROLL'"
    elif table=="work_day_status":
        extra="AND l.kind<>'DAY'"
    elif table in ("attendance_records","work_schedules"):
        finish="check_out_at" if table=="attendance_records" else "end_at"
        last=f"max({first},coalesce(date({x}.{finish}-1,'unixepoch','+9 hours'),{first}))"
        if table=="work_schedules":
            schedule_check=f""" OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id={x}.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date={first})"""
    result=f"""EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id={x}.employee_id
            AND l.first_day<={last} AND l.last_day>={first} {extra})"""
    return result + schedule_check


for table in ("attendance_records","break_records","work_schedules","work_schedule_substitutions",
              "attendance_allocations","work_day_status","employee_leaves","weekly_attendance_confirmations"):
    for op, refs in (("INSERT",("NEW",)),("UPDATE",("OLD","NEW")),("DELETE",("OLD",))):
        guard("tr_v11_lock_"+table+"_"+op,op,table," OR ".join(locked(table,x) for x in refs),
              "attendance period locked")
guard("tr_v11_locked_record","UPDATE","attendance_records",
      """OLD.confirmed_at IS NOT NULL AND (NEW.confirmed_at IS NOT NULL OR
      NEW.review_reason IS NOT OLD.review_reason)""","unconfirm record separately")
guard("tr_v11_allocated_record","UPDATE","attendance_records",
      """EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id=OLD.record_id)
        AND (NEW.check_in_at<>OLD.check_in_at OR NEW.check_out_at IS NOT OLD.check_out_at
        OR NEW.work_date<>OLD.work_date OR NEW.status<>OLD.status
        OR NEW.no_break_confirmed<>OLD.no_break_confirmed)""","remove allocations first")
for op,refs in (("INSERT",("NEW",)),("UPDATE",("OLD","NEW")),("DELETE",("OLD",))):
    guard("tr_v11_break_allocated_"+op,op,"break_records",
          " OR ".join(f"EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id={x}.record_id)" for x in refs),
          "remove allocations first")
guard("tr_v11_day_delete","DELETE","work_day_status","OLD.confirmed_at IS NOT NULL","day confirmed")
guard("tr_v11_day_update","UPDATE","work_day_status",
      "OLD.confirmed_at IS NOT NULL AND (NEW.confirmed_at IS NOT NULL OR "+
      " OR ".join("OLD."+k+" IS NOT NEW."+k for k in (
          "day_status_id","employee_id","work_date","day_type","attendance_status","counts_as_attended",
          "late_seconds","early_leave_seconds","leave_type","reason","reviewed_at","reviewed_by"))+")",
      "unconfirm day separately")

OBJECTS = {m[2]:sql for sql in DDL if (m:=re.match(
    r"CREATE (?:UNIQUE )?(TABLE|VIEW|INDEX|TRIGGER) (\w+)",sql))}


def complete(conn):
    for table,columns in COLUMNS.items():
        if not columns.keys() <= {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            return False
    actual=dict(conn.execute("SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL"))
    return all(" ".join(actual.get(name,"").split())==" ".join(sql.split()) for name,sql in OBJECTS.items())
