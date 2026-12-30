"""Explicit offline v4 -> v5 employment conditions migration with independent backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.employment_conditions_schema import CONDITION_COLUMNS_SQL, CONDITION_GUARDS_SQL
from app.database.schema_versions import schema_version, CONDITION_COLUMNS, CONDITION_OBJECTS
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class ConditionsMigrationResult:
    migrated: bool
    backup: Path | None
    term_count: int


def _existing_file(db):
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    return db


def _inspect(conn):
    version = schema_version(conn)
    if version not in (4, 5):
        raise MigrationError("v4 DB가 필요합니다. 이전 마이그레이션을 먼저 수행하세요.")
    integrity(conn, version=version)
    if version == 4:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(employment_terms)")}
        objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        if columns & CONDITION_COLUMNS or objects & CONDITION_OBJECTS:
            raise MigrationError("v4 DB에 일부 v5 객체가 있습니다. 수동 덮어쓰기를 하지 말고 DB를 확인하세요.")
    return version, conn.execute("SELECT count(*) FROM employment_terms").fetchone()[0]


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
            if version == 5:
                conn.rollback()
                return ConditionsMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else
                      db.with_name(db.stem + ".pre_v5_" +
                                   datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") +
                                   "_" + uuid4().hex[:8] + ".db"))
            _backup(db, target, version=4)
            for sql in CONDITION_COLUMNS_SQL + CONDITION_GUARDS_SQL:
                conn.execute(sql)
            conn.execute("PRAGMA user_version=5")
            integrity(conn, version=5)
            if conn.execute("SELECT count(*) FROM employment_terms").fetchone()[0] != count:
                raise MigrationError("근로계약 수 보존 검증 실패.")
            conn.commit()
            return ConditionsMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
