"""Attendance schema compatibility and administrator security versions."""
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS
LEGACY_SCHEMA_VERSION = 1
ADMIN_ROLE_SCHEMA_VERSION = 2
CURRENT_SCHEMA_VERSION = 7
SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2, 3, 4, 5, 6, 7})
ROLE_SCHEMA_VERSIONS = frozenset({2, 3, 4, 5, 6, 7})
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
    version = schema_version(conn)
    return (version == 1 or
            (version in ROLE_SCHEMA_VERSIONS and role_schema_complete(conn)
             and (version < 3 or employee_schema_complete(conn))
             and (version < 4 or profile_schema_complete(conn))
             and (version < 5 or conditions_schema_complete(conn))
             and (version < 6 or schedule_schema_complete(conn))
             and (version < 7 or variable_schema_complete(conn))))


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
