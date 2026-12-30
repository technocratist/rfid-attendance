"""Explicit offline v3 -> v4 employee profile migration with independent backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.employee_profile_schema import PROFILE_COLUMNS_SQL, PROFILE_GUARDS_SQL
from app.database.schema_versions import schema_version, PROFILE_COLUMNS, PROFILE_OBJECTS
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class EmployeeMigrationResult:
    migrated: bool
    backup: Path | None
    employee_count: int


def _existing_file(db):
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    return db


def _inspect(conn):
    version = schema_version(conn)
    if version not in (3, 4):
        raise MigrationError("v3 DB가 필요합니다. 이전 마이그레이션을 먼저 수행하세요.")
    integrity(conn, version=version)
    if version == 3:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(employees)")}
        objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        if columns & PROFILE_COLUMNS or objects & PROFILE_OBJECTS:
            raise MigrationError("v3 DB에 일부 v4 객체가 있습니다. 수동 덮어쓰기를 하지 말고 DB를 확인하세요.")
    return version, conn.execute("SELECT count(*) FROM employees").fetchone()[0]


def check_migration(db):
    """Read-only inspection; no backup or migration."""
    with closing(get_connection(_existing_file(db), read_only=True)) as conn:
        conn.execute("BEGIN")
        return _inspect(conn)


def migrate(db, *, backup=None):
    """All programs must be stopped. Repeat preflight under a writer reservation."""
    db = _existing_file(db)
    with instance_lock(db.with_name(db.name + ".rfid-launcher.lock")), closing(get_connection(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            version, count = _inspect(conn)
            if version == 4:
                conn.rollback()
                return EmployeeMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else
                      db.with_name(db.stem + ".pre_v4_" +
                                   datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") +
                                   "_" + uuid4().hex[:8] + ".db"))
            _backup(db, target, version=3)
            for sql in PROFILE_COLUMNS_SQL + PROFILE_GUARDS_SQL:
                conn.execute(sql)
            conn.execute("PRAGMA user_version=4")
            integrity(conn, version=4)
            if conn.execute("SELECT count(*) FROM employees").fetchone()[0] != count:
                raise MigrationError("직원 수 보존 검증 실패.")
            conn.commit()
            return EmployeeMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
