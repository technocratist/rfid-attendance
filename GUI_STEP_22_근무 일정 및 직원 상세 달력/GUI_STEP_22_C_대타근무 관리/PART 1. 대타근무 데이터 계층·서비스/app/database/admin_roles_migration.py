"""Explicit, offline administrator-role migration. No production database is auto-opened."""
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
import os
import re
import sqlite3
import tempfile

from app.database.connection import get_connection
from app.database.schema_versions import ROLE_SCHEMA_VERSIONS, SUPPORTED_SCHEMA_VERSIONS, work_schedule_schema_complete, substitution_schema_complete
from app.database.schema_versions import schema_version, role_schema_complete, employee_schema_complete, profile_schema_complete, conditions_schema_complete, schedule_schema_complete, variable_schema_complete, card_state_schema_complete
from app.database.admin_roles_schema import ROLE_COLUMNS_SQL, ROLE_GUARDS_SQL
from app.infrastructure.password_hasher import check_hash_format
from app.models.audit import AuditActor
from app.repositories.audit_repository import AuditRepository
from app.services.admin_registration_policy import normalize_username
from scripts.windows_autostart import instance_lock


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class MigrationResult:
    migrated: bool
    backup: Path | None
    account_count: int


def integrity(conn, *, version):
    if version not in SUPPORTED_SCHEMA_VERSIONS or schema_version(conn) != version:
        raise MigrationError("지원하지 않는 DB 스키마입니다.")
    source = Path(__file__).with_name("schema_v1.sql").read_text(encoding="utf-8")
    required = {(kind.lower(), name) for kind, name in re.findall(
        r"^CREATE\s+(?:UNIQUE\s+)?(TABLE|VIEW|INDEX|TRIGGER)\s+([a-zA-Z_][a-zA-Z_0-9]*)",
        source, re.MULTILINE)}
    actual = {tuple(row) for row in conn.execute("SELECT type,name FROM sqlite_schema")}
    if not required <= actual or (version in ROLE_SCHEMA_VERSIONS and not role_schema_complete(conn)) or (version >= 3 and not employee_schema_complete(conn)) or (version >= 4 and not profile_schema_complete(conn)) or (version >= 5 and not conditions_schema_complete(conn)) or (version >= 6 and not schedule_schema_complete(conn)) or (version >= 7 and not variable_schema_complete(conn)) or (version >= 8 and not card_state_schema_complete(conn)) or (version >= 9 and not work_schedule_schema_complete(conn)) or (version >= 10 and not substitution_schema_complete(conn)):
        raise MigrationError("필수 DB 스키마가 누락되었습니다.")
    if [r[0] for r in conn.execute("PRAGMA integrity_check")] != ["ok"]:
        raise MigrationError("DB 무결성 검사 실패.")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise MigrationError("DB 외래키 검사 실패.")
    if version in ROLE_SCHEMA_VERSIONS:
        count, supers, invalid = conn.execute("""SELECT count(*),
           coalesce(sum(role='SUPER_ADMIN' AND is_active=1 AND deleted_at IS NULL),0),
           coalesce(sum((deleted_at IS NULL)<>(deleted_by IS NULL) OR
                        (deleted_at IS NOT NULL AND is_active<>0)),0) FROM admin_users""").fetchone()
        if (count and supers != 1) or invalid:
            raise MigrationError("관리자 권한 무결성 검사 실패.")


def _choose(conn, username, branch_code):
    count = conn.execute("SELECT count(*) FROM admin_users").fetchone()[0]
    if not count:
        if username is not None:
            raise MigrationError("빈 관리자 테이블에는 최고 관리자 지정 옵션을 사용하지 않습니다.")
        return count, None, None
    if username is None:
        raise MigrationError("기존 관리자 계정이 있습니다. --super-admin으로 활성 계정을 명시하세요.")
    try:
        name = normalize_username(username)
        row = conn.execute("""SELECT admin_id,username,is_active,password_hash
            FROM admin_users WHERE username=? COLLATE NOCASE""", (name,)).fetchone()
        if row is None or not row["is_active"] or normalize_username(row["username"]) != name:
            raise ValueError
        check_hash_format(row["password_hash"])
    except Exception:
        raise MigrationError("활성 관리자 계정과 지원되는 비밀번호 해시를 확인하세요.") from None
    branches = conn.execute("SELECT branch_id FROM branches WHERE (? IS NULL OR branch_code=?)",
                            (branch_code,branch_code)).fetchall()
    if len(branches) != 1:
        raise MigrationError("감사 로그의 작업 지점을 --branch-code로 지정하세요.")
    return count, row["admin_id"], branches[0][0]


def _backup(db, target, *, version=1):
    """Caller holds the source write reservation and attendance launcher lock."""
    if target.suffix.lower() != ".db" or target.resolve() == db or target.exists() or target.is_symlink():
        raise MigrationError("백업 경로가 이미 존재하거나 원본 DB와 같습니다.")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".pre-v{version + 1}-", suffix=".db", dir=target.parent)
    os.close(fd)
    temp = Path(raw)
    try:
        with closing(get_connection(db, read_only=True)) as src, closing(sqlite3.connect(temp)) as dst:
            src.backup(dst, pages=128)
            if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise MigrationError("독립 백업 생성 실패.")
            integrity(dst, version=version)
        with temp.open("r+b") as f:
            f.flush()
            os.fsync(f.fileno())
        # No clobber even if a concurrent process creates the target.
        os.link(temp, target)
        if os.name != "nt":
            folder_fd = os.open(target.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(folder_fd)
            finally:
                os.close(folder_fd)
        return target
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(str(temp)+suffix).unlink(missing_ok=True)


def check_migration(db, *, super_admin=None, branch_code=None):
    """Read-only preflight. Apply repeats every check under a write lock."""
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    with closing(get_connection(db, read_only=True)) as conn:
        version = schema_version(conn)
        if version not in (1, 2):
            raise MigrationError("지원하지 않는 DB 스키마입니다.")
        integrity(conn, version=version)
        if version == 1:
            count, _, _ = _choose(conn, super_admin, branch_code)
        else:
            count = conn.execute("SELECT count(*) FROM admin_users").fetchone()[0]
            if super_admin is not None:
                current = conn.execute("SELECT username FROM admin_users WHERE role='SUPER_ADMIN'").fetchone()
                if current is None or current[0].lower() != normalize_username(super_admin):
                    raise MigrationError("이미 적용된 최고 관리자를 변경할 수 없습니다.")
        return version, count


def migrate(db, *, super_admin=None, branch_code=None, backup=None):
    db = Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    with instance_lock(db.with_name(db.name+".rfid-launcher.lock")), closing(get_connection(db)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = schema_version(conn)
            if version == 2:
                integrity(conn, version=2)
                if super_admin is not None:
                    current = conn.execute("SELECT username FROM admin_users WHERE role='SUPER_ADMIN'").fetchone()
                    if current is None or current[0].lower() != normalize_username(super_admin):
                        raise MigrationError("이미 적용된 최고 관리자를 변경할 수 없습니다.")
                count = conn.execute("SELECT count(*) FROM admin_users").fetchone()[0]
                conn.rollback()
                return MigrationResult(False, None, count)
            integrity(conn, version=1)
            count, admin_id, branch = _choose(conn, super_admin, branch_code)
            target = (Path(backup).expanduser().absolute() if backup else
                      db.with_name(db.stem+".pre_v2_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]+".db"))
            _backup(db, target)
            for sql in ROLE_COLUMNS_SQL:
                conn.execute(sql)
            if admin_id is not None:
                conn.execute("UPDATE admin_users SET role='SUPER_ADMIN',updated_at=unixepoch() WHERE admin_id=?", (admin_id,))
                AuditRepository(conn).append(
                    branch_id=branch, actor=AuditActor.system(), action="UPDATE", table="admin_users",
                    target_id=admin_id, before={"role":"ADMIN","_changed_fields":["role"]},
                    after={"role":"SUPER_ADMIN","_changed_fields":["role"]},
                    reason="STEP 18.8.1 최고 관리자 지정 (스키마 마이그레이션)")
            for sql in ROLE_GUARDS_SQL:
                conn.execute(sql)
            conn.execute("PRAGMA user_version=2")
            integrity(conn, version=2)
            conn.commit()
            return MigrationResult(True, target, count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
