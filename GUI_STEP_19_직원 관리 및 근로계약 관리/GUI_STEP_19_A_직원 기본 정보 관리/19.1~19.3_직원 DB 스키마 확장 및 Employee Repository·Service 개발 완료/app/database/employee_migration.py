"""Explicit offline v2 -> v3 employee migration with independent backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.employee_schema import EMPLOYEE_COLUMNS_SQL, EMPLOYEE_GUARDS_SQL
from app.database.schema_versions import schema_version, EMPLOYEE_COLUMNS, EMPLOYEE_OBJECTS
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
    if version not in (2, 3):
        raise MigrationError("v2 DB가 필요합니다. v1은 먼저 관리자 권한 마이그레이션을 수행하세요.")
    integrity(conn, version=version)
    if version == 2:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(employees)")}
        objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        if columns & EMPLOYEE_COLUMNS or objects & EMPLOYEE_OBJECTS:
            raise MigrationError("v2 DB에 일부 v3 객체가 있습니다. 수동 덮어쓰기를 하지 말고 DB를 확인하세요.")
        # Do not choose between two existing people or change their codes.
        if conn.execute("""SELECT 1 FROM employees
            GROUP BY branch_id, employee_code COLLATE NOCASE
            HAVING count(*) > 1 LIMIT 1""").fetchone():
            raise MigrationError("같은 지점에 대소문자만 다른 사번이 있습니다. 기존 데이터 확인이 필요합니다.")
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
            if version == 3:
                conn.rollback()
                return EmployeeMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else
                      db.with_name(db.stem + ".pre_v3_" +
                                   datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") +
                                   "_" + uuid4().hex[:8] + ".db"))
            _backup(db, target, version=2)
            for sql in EMPLOYEE_COLUMNS_SQL + EMPLOYEE_GUARDS_SQL:
                conn.execute(sql)
            conn.execute("PRAGMA user_version=3")
            integrity(conn, version=3)
            if conn.execute("SELECT count(*) FROM employees").fetchone()[0] != count:
                raise MigrationError("직원 수 보존 검증 실패.")
            conn.commit()
            return EmployeeMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
