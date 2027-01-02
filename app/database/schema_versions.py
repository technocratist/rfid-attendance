"""Attendance schema compatibility and administrator security versions."""
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS
LEGACY_SCHEMA_VERSION = 1
ADMIN_ROLE_SCHEMA_VERSION = 2
CURRENT_SCHEMA_VERSION = 12
SUPPORTED_SCHEMA_VERSIONS = frozenset(range(1, CURRENT_SCHEMA_VERSION + 1))
ROLE_SCHEMA_VERSIONS = frozenset(v for v in SUPPORTED_SCHEMA_VERSIONS if v >= 2)
EMPLOYEE_SCHEMA_VERSIONS = frozenset(v for v in SUPPORTED_SCHEMA_VERSIONS if v >= 3)
PROFILE_SCHEMA_VERSIONS = frozenset(v for v in SUPPORTED_SCHEMA_VERSIONS if v >= 4)
ATTENDANCE_QUERY_SCHEMA_VERSIONS = frozenset(v for v in SUPPORTED_SCHEMA_VERSIONS if v >= 8)
ADMIN_ROLE_COLUMNS = frozenset({"role", "deleted_at", "deleted_by"})
ROLE_OBJECTS = frozenset({
    ("index", "ux_single_super_admin"),
    ("trigger", "tr_admin_role_insert"),
    ("trigger", "tr_admin_role_update"),
    ("trigger", "tr_admin_no_delete"),
})
EMPLOYEE_COLUMNS = frozenset({"position", "revision"})
EMPLOYEE_OBJECTS = frozenset({
    ("index", "ux_employee_branch_code_nocase"),
    ("index", "ix_employee_branch_status_name"),
    ("trigger", "tr_employee_v3_validate_insert"),
    ("trigger", "tr_employee_v3_validate_update"),
    ("trigger", "tr_employee_v3_identity_revision"),
})


PROFILE_COLUMNS = frozenset({"workplace_code", "deleted_at", "deleted_by"})
PROFILE_OBJECTS = frozenset({
    ("index", "ix_employee_visible"),
    ("trigger", "tr_employee_v4_insert"),
    ("trigger", "tr_employee_v4_delete_state"),
    ("trigger", "tr_employee_v4_no_delete"),
})

def profile_schema_complete(conn):
    return _complete(conn, "employees", PROFILE_COLUMNS, PROFILE_OBJECTS)


def schema_version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _complete(conn, table, columns, objects):
    # table names are exclusively internal literals.
    actual_columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    actual_objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
    return columns <= actual_columns and objects <= actual_objects


def role_schema_complete(conn):
    return _complete(conn, "admin_users", ADMIN_ROLE_COLUMNS, ROLE_OBJECTS)


def employee_schema_complete(conn):
    return _complete(conn, "employees", EMPLOYEE_COLUMNS, EMPLOYEE_OBJECTS)


def supports_attendance_schema(conn):
    from app.database.attendance_correction_schema import complete
    from app.database.payroll_policy_schema import complete as payroll_complete
    version = schema_version(conn)
    return (version == 1 or
            (version in ROLE_SCHEMA_VERSIONS and role_schema_complete(conn)
             and (version < 3 or employee_schema_complete(conn))
             and (version < 4 or profile_schema_complete(conn))
             and (version < 5 or conditions_schema_complete(conn))
             and (version < 6 or schedule_schema_complete(conn))
             and (version < 7 or variable_schema_complete(conn))
             and (version < 8 or card_state_schema_complete(conn))
             and (version < 9 or work_schedule_schema_complete(conn))
             and (version < 10 or substitution_schema_complete(conn))
             and (version < 11 or complete(conn))
             and (version < 12 or payroll_complete(conn))))


def substitution_schema_complete(conn):
    from app.database.substitution_schema import COLUMNS, OBJECTS
    table = "work_schedule_substitutions"
    return (_complete(conn, table, COLUMNS, OBJECTS)
            and any(r[1]=="uq_substitution_successor" and r[2]==1 and r[4]==1
                    for r in conn.execute("PRAGMA index_list(work_schedule_substitutions)"))
            and [r[2] for r in conn.execute("PRAGMA index_info(uq_substitution_successor)")]
                == ["previous_substitution_id"]
            and any(r[2]==table and r[3]=="previous_substitution_id" and r[4]=="substitution_id"
                    for r in conn.execute("PRAGMA foreign_key_list(work_schedule_substitutions)")))


CONDITION_COLUMNS = frozenset({"daily_scheduled_seconds", "daily_break_seconds", "conditions_confirmed"})
CONDITION_OBJECTS = frozenset({("trigger", "tr_employment_conditions_insert"),
                               ("trigger", "tr_employment_conditions_update")})


def conditions_schema_complete(conn):
    return _complete(conn, "employment_terms", CONDITION_COLUMNS, CONDITION_OBJECTS)


SCHEDULE_COLUMNS = frozenset(SCHEDULE_DETAIL_FIELDS)
SCHEDULE_OBJECTS = frozenset({("trigger", "tr_contract_schedule_insert"),
                              ("trigger", "tr_contract_schedule_update")})


def schedule_schema_complete(conn):
    return _complete(conn, "employment_terms", SCHEDULE_COLUMNS, SCHEDULE_OBJECTS)


VARIABLE_OBJECTS = frozenset({("table","employment_variable_shifts"),
    ("trigger","tr_variable_shift_insert"),("trigger","tr_variable_shift_update"),
    ("trigger","tr_variable_shift_term_update")})
VARIABLE_COLUMNS = frozenset({"term_id","work_date","work_start_minute","work_end_minute","break_start_minute","break_end_minute"})


def variable_schema_complete(conn):
    return _complete(conn,"employment_variable_shifts",VARIABLE_COLUMNS,VARIABLE_OBJECTS)


CARD_COLUMNS = frozenset({"card_id","branch_id","uid","card_number","status","created_at","updated_at"})
ASSIGNMENT_COLUMNS = frozenset({"assignment_id","branch_id","card_id","employee_id",
    "assigned_at","returned_at","assigned_by","returned_by","return_reason"})
CARD_OBJECTS = frozenset({
    ("view","v_card_registry"),
    ("index","uq_card_live_number"),
    ("index","uq_assignment_active_card"), ("index","uq_assignment_active_employee"),
    ("trigger","cards_identity_no_update"), ("trigger","assignment_identity_no_update"),
    ("trigger","assignment_valid_insert"), ("trigger","cards_close_assignment_first"),
    ("trigger","employee_close_assignment_first"),
})


def card_schema_complete(conn):
    """Gate admin writes on the existing card/assignment schema and key guards.

    No changes to legacy attendance schema checks or user_version.
    """
    if not (_complete(conn,"rfid_cards",CARD_COLUMNS,CARD_OBJECTS)
            and _complete(conn,"card_assignments",ASSIGNMENT_COLUMNS,frozenset())):
        return False
    cards = {r[1]:(r[2],r[4]) for r in conn.execute("PRAGMA index_list(rfid_cards)")}
    assignments = {r[1]:(r[2],r[4]) for r in conn.execute("PRAGMA index_list(card_assignments)")}
    # Unique+partial indexes, not merely an object with the expected name.
    if cards.get("uq_card_live_number") != (1,1) or any(
            assignments.get(i) != (1,1) for i in ("uq_assignment_active_card","uq_assignment_active_employee")):
        return False
    def fields(index):
        return tuple(r[0] for r in conn.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno",(index,)))
    return (fields("uq_card_live_number")==("branch_id","card_number")
            and fields("uq_assignment_active_card")==("card_id",)
            and fields("uq_assignment_active_employee")==("employee_id",)
            and any(unique==(1,0) and fields(index)==("branch_id","uid")
                    for index,unique in cards.items()))


CARD_STATE_COLUMNS=frozenset({"incident_id","branch_id","card_id","assignment_id","status",
    "reported_at","reported_by","reason","replacement_assignment_id"})
CARD_STATE_OBJECTS=frozenset({
    ("table","rfid_card_incidents"),("index","uq_card_canonical_uid"),
    ("trigger","tr_card_v8_terminal"),("trigger","tr_card_incident_insert"),
    ("trigger","tr_card_incident_replacement"),("trigger","tr_card_incident_no_delete"),
})

def card_state_schema_complete(conn):
    if not (_complete(conn,"rfid_card_incidents",CARD_STATE_COLUMNS,CARD_STATE_OBJECTS)
            and card_schema_complete(conn)):
        return False
    indexes={r[1]:(r[2],r[4]) for r in conn.execute("PRAGMA index_list(rfid_cards)")}
    sql=conn.execute("SELECT sql FROM sqlite_schema WHERE name='uq_card_canonical_uid'").fetchone()
    guard=conn.execute("SELECT sql FROM sqlite_schema WHERE name='cards_close_assignment_first'").fetchone()
    table=conn.execute("SELECT sql FROM sqlite_schema WHERE name='rfid_cards'").fetchone()
    return (indexes.get("uq_card_canonical_uid")== (1,0)
            and sql is not None and "upper(trim(uid,char(32)||char(9)||char(13)||char(10)))" in "".join(sql[0].lower().split())
            and all(token in guard[0] and token in table[0] for token in ("'DAMAGED'","'DEFECTIVE'")))


def work_schedule_schema_complete(conn):
    from app.database.work_schedule_schema import (WORK_SCHEDULE_COLUMNS, SUBSTITUTION_COLUMNS,
                                                   WORK_SCHEDULE_OBJECTS)
    from app.models.work_schedule import WEEKDAY_TEMPLATE_FIELDS
    if not (_complete(conn, "work_schedules", WORK_SCHEDULE_COLUMNS, WORK_SCHEDULE_OBJECTS)
            and _complete(conn, "work_schedule_templates", frozenset(("term_id", *WEEKDAY_TEMPLATE_FIELDS)), frozenset())
            and _complete(conn, "work_schedule_substitutions", SUBSTITUTION_COLUMNS, frozenset())):
        return False
    def fields(name):
        return tuple(r[0] for r in conn.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (name,)))
    def unique_partial(table, name):
        return any(r[1]==name and r[2]==1 and r[4]==1 for r in conn.execute(f"PRAGMA index_list({table})"))
    return (fields("ix_event_reviews_record")==("record_id",)
            and fields("uq_work_schedule_active_interval")==("employee_id","start_at","end_at")
            and unique_partial("work_schedules","uq_work_schedule_active_interval")
            and fields("uq_work_substitution_active_replacement")==("replacement_schedule_id",)
            and unique_partial("work_schedule_substitutions","uq_work_substitution_active_replacement"))
