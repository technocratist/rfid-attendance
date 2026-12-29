"""Attendance schema compatibility and administrator security version."""
LEGACY_SCHEMA_VERSION = 1
CURRENT_SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2})
ADMIN_ROLE_COLUMNS = frozenset({"role", "deleted_at", "deleted_by"})
ROLE_OBJECTS = frozenset({
    ("index", "ux_single_super_admin"),
    ("trigger", "tr_admin_role_insert"),
    ("trigger", "tr_admin_role_update"),
    ("trigger", "tr_admin_no_delete"),
})


def schema_version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def role_schema_complete(conn):
    columns = {r[1] for r in conn.execute("PRAGMA table_info(admin_users)")}
    objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
    return ADMIN_ROLE_COLUMNS <= columns and ROLE_OBJECTS <= objects


def supports_attendance_schema(conn):
    version = schema_version(conn)
    return version == 1 or (version == 2 and role_schema_complete(conn))
