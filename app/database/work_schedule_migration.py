"""Offline additive v8 -> v9 migration; one transaction, independent v8 backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.schema_versions import schema_version
from app.database.work_schedule_schema import WORK_SCHEDULE_SQL, WORK_SCHEDULE_COLUMNS, WORK_SCHEDULE_OBJECTS
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class WorkScheduleMigrationResult:
    migrated: bool
    backup: Path | None
    schedule_count: int


def _existing(db):
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    return db


def _inspect(conn):
    version = schema_version(conn)
    if version not in (8, 9):
        raise MigrationError("v8 DB가 필요합니다. 이전 마이그레이션을 먼저 적용하세요.")
    integrity(conn, version=version)
    if version == 8:
        objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        columns = {r[1] for r in conn.execute("PRAGMA table_info(work_schedules)")}
        if objects & WORK_SCHEDULE_OBJECTS or columns & WORK_SCHEDULE_COLUMNS:
            raise MigrationError("일부 v9 객체가 이미 존재합니다. 자동 수정하지 않습니다.")
        # Preserve every original row; do not silently select a winner.
        if conn.execute("""SELECT 1 FROM work_schedules a JOIN work_schedules b
            ON a.employee_id=b.employee_id AND a.schedule_id<b.schedule_id
            AND a.start_at<b.end_at AND b.start_at<a.end_at
            WHERE a.status='PLANNED' AND b.status='PLANNED' LIMIT 1""").fetchone():
            raise MigrationError("기존 활성 근무 일정이 겹칩니다. 마이그레이션 전 수동 검토가 필요합니다.")
    return version, conn.execute("SELECT count(*) FROM work_schedules").fetchone()[0]


def check_migration(db):
    with closing(get_connection(_existing(db), read_only=True)) as conn:
        conn.execute("BEGIN")
        return _inspect(conn)


def _apply_schema(conn):
    # executescript() could commit the outer transaction. Execute each DDL
    # statement on the caller's explicit transaction with foreign_keys ON.
    for sql in WORK_SCHEDULE_SQL:
        conn.execute(sql)


def migrate(db, *, backup=None):
    db = _existing(db)
    with instance_lock(db.with_name(db.name+".rfid-launcher.lock")), closing(get_connection(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            version, count = _inspect(conn)
            if version == 9:
                conn.rollback()
                return WorkScheduleMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else db.with_name(
                db.stem+".pre_v9_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]+".db"))
            _backup(db, target, version=8)
            _apply_schema(conn)
            conn.execute("PRAGMA user_version=9")
            integrity(conn, version=9)
            conn.commit()
            return WorkScheduleMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
