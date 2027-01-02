"""Offline additive v11 -> v12 migration; one transaction, independent v11 backup."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.schema_versions import schema_version
from app.database.payroll_policy_schema import DDL, FIELDS, OBJECTS
from app.database.schema_versions import supports_attendance_schema
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class PayrollMigrationResult:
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
    if version not in (11,12) or not supports_attendance_schema(conn):
        raise MigrationError("정상적인 v11 또는 v12 DB가 필요합니다.")
    integrity(conn,version=version)
    if version==11:
        objects={r[0] for r in conn.execute("SELECT name FROM sqlite_schema")}
        columns={r[1] for r in conn.execute("PRAGMA table_info(minimum_wages)")}
        if (OBJECTS.keys() & objects or FIELDS.keys() & columns or
            not {"minimum_wage_overlap_insert","minimum_wage_overlap_update"}<=objects):
            raise MigrationError("최저시급 스키마가 일부 변경되었습니다.")
    if conn.execute("""SELECT 1 FROM minimum_wages w WHERE
        date(effective_from,'+0 days') IS NOT effective_from OR
        date(effective_to,'+0 days') IS NOT effective_to OR EXISTS(
          SELECT 1 FROM minimum_wages x WHERE x.wage_rule_id<>w.wage_rule_id AND
          x.effective_from<w.effective_to AND w.effective_from<x.effective_to)""").fetchone():
        raise MigrationError("기존 최저시급 기간 오류 또는 중복입니다. 원본을 확인하세요.")
    if version==12 and conn.execute("""SELECT wage_rule_id,revision,effective_from,effective_to,
        hourly_wage_krw,source_url FROM minimum_wages EXCEPT SELECT wage_rule_id,revision,
        effective_from,effective_to,hourly_wage_krw,source_url FROM minimum_wage_versions""").fetchone():
        raise MigrationError("현재 정책과 버전 이력이 일치하지 않습니다.")
    return version,conn.execute("SELECT count(*) FROM minimum_wages").fetchone()[0]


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
            if version == 12:
                conn.rollback()
                return PayrollMigrationResult(False, None, count)
            target = (Path(backup).expanduser().absolute() if backup else db.with_name(
                db.stem+".pre_v12_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]+".db"))
            _backup(db, target, version=11)
            _apply_schema(conn)
            conn.execute("PRAGMA user_version=12")
            if _inspect(conn) != (12, count):
                raise MigrationError("최저시급 검증 실패")
            conn.commit()
            return PayrollMigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
