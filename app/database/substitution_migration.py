"""Offline additive v9 -> v10 migration; one transaction, independent v9 backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.schema_versions import schema_version
from app.database.substitution_schema import DDL, COLUMNS, OBJECTS
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class SubstitutionMigrationResult:
    migrated: bool
    backup: Path | None
    link_count: int


def _existing(db):
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    return db


def _inspect(conn):
    version = schema_version(conn)
    if version not in (9, 10):
        raise MigrationError("v9 DB가 필요합니다. 이전 마이그레이션을 먼저 적용하세요.")
    integrity(conn, version=version)
    if version == 9:
        objects = {tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        columns = {r[1] for r in conn.execute("PRAGMA table_info(work_schedule_substitutions)")}
        if objects & OBJECTS or columns & COLUMNS:
            raise MigrationError("일부 v10 객체가 이미 존재합니다. 자동 수정하지 않습니다.")
    if conn.execute("""SELECT 1 FROM work_schedule_substitutions l
          JOIN work_schedules o ON o.schedule_id=l.original_schedule_id
          JOIN work_schedules r ON r.schedule_id=l.replacement_schedule_id
          JOIN employees a ON a.employee_id=o.employee_id JOIN employees b ON b.employee_id=r.employee_id
          WHERE l.status='ACTIVE' AND (o.status<>'PLANNED' OR r.status<>'PLANNED'
            OR o.schedule_kind<>'CONTRACTED' OR r.schedule_kind<>'EXTRA'
            OR o.employee_id=r.employee_id OR a.branch_id<>b.branch_id
            OR r.start_at<o.start_at OR r.end_at>o.end_at) LIMIT 1""").fetchone():
        raise MigrationError("기존 대타 연결을 먼저 검토하세요.")
    return version, conn.execute("SELECT count(*) FROM work_schedule_substitutions").fetchone()[0]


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
            if version == 10:
                conn.rollback()
                return SubstitutionMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else db.with_name(
                db.stem+".pre_v10_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]+".db"))
            _backup(db, target, version=9)
            _apply_schema(conn)
            conn.execute("PRAGMA user_version=10")
            if _inspect(conn) != (10, count):
                raise MigrationError("대타 이력 검증 실패")
            conn.commit()
            return SubstitutionMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
