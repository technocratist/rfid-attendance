"""Offline additive v10 -> v11 migration; one transaction, independent v10 backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.schema_versions import schema_version
from app.database.attendance_correction_schema import DDL, COLUMNS, OBJECTS, complete
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class CorrectionMigrationResult:
    migrated: bool
    backup: Path | None
    record_count: int


def _existing(db):
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    return db


def _inspect(conn):
    version = schema_version(conn)
    if version not in (10,11):
        raise MigrationError("정상적인 v10 원본 또는 v11 DB가 필요합니다.")
    integrity(conn,version=version)
    if version==10:
        objects={r[0] for r in conn.execute("SELECT name FROM sqlite_schema")}
        existing={"attendance_no_overlap_insert","attendance_no_overlap_update","uq_employee_open_session"}
        if (OBJECTS.keys()-existing) & objects or any(
            fields.keys() & {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for table,fields in COLUMNS.items()):
            raise MigrationError("부분 적용된 v11 DB입니다. 백업을 확인하세요.")
    elif not complete(conn):
        raise MigrationError("v11 제약 조건이 누락되었거나 변경되었습니다.")
    return version,conn.execute("SELECT count(*) FROM attendance_records").fetchone()[0]


def check_migration(db):
    with closing(get_connection(_existing(db), read_only=True)) as conn:
        conn.execute("BEGIN")
        return _inspect(conn)


def _apply_schema(conn):
    # executescript() could commit the outer transaction. Execute each DDL
    # statement on the caller's explicit transaction with foreign_keys ON.
    for sql in DDL:
        conn.execute(sql)


def migrate(db, *, backup=None):
    db = _existing(db)
    with instance_lock(db.with_name(db.name+".rfid-launcher.lock")), closing(get_connection(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            version, count = _inspect(conn)
            if version == 11:
                conn.rollback()
                return CorrectionMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else db.with_name(
                db.stem+".pre_v11_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]+".db"))
            _backup(db, target, version=10)
            _apply_schema(conn)
            conn.execute("PRAGMA user_version=11")
            if _inspect(conn) != (11, count):
                raise MigrationError("출퇴근 기록 검증 실패")
            conn.commit()
            return CorrectionMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
