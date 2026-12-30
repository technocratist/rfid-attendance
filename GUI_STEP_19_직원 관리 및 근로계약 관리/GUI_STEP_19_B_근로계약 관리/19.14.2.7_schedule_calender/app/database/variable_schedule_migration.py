"""Explicit offline v6 -> v7 variable schedule dates migration with independent backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.variable_schedule_schema import VARIABLE_SCHEDULE_SQL
from app.database.schema_versions import schema_version, VARIABLE_OBJECTS
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class VariableMigrationResult:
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
    if version not in (6, 7):
        raise MigrationError("v6 DB가 필요합니다. 이전 마이그레이션을 먼저 수행하세요.")
    integrity(conn, version=version)
    if version == 6:
        objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        if objects & VARIABLE_OBJECTS:
            raise MigrationError("v6 DB에 일부 v7 객체가 있습니다. 수동 덮어쓰기를 하지 말고 DB를 확인하세요.")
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
            if version == 7:
                conn.rollback()
                return VariableMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else
                      db.with_name(db.stem + ".pre_v7_" +
                                   datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") +
                                   "_" + uuid4().hex[:8] + ".db"))
            _backup(db, target, version=6)
            for sql in VARIABLE_SCHEDULE_SQL:
                conn.execute(sql)
            conn.execute("PRAGMA user_version=7")
            integrity(conn, version=7)
            if conn.execute("SELECT count(*) FROM employment_terms").fetchone()[0] != count:
                raise MigrationError("근로계약 수 보존 검증 실패.")
            conn.commit()
            return VariableMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
