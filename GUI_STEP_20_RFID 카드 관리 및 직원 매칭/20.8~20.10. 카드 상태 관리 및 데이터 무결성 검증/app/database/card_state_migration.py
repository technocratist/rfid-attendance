"""Offline v7->v8: rebuild only rfid_cards, preserving every original row and FK."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

from app.database.admin_roles_migration import MigrationError, integrity, _backup
from app.database.connection import get_connection
from app.database.card_state_schema import CARD_TABLE_SQL, CLOSE_GUARD_SQL, CARD_STATE_SQL
from app.database.schema_versions import schema_version, card_schema_complete, CARD_STATE_OBJECTS
from scripts.windows_autostart import instance_lock


@dataclass(frozen=True)
class CardStateMigrationResult:
    migrated: bool
    backup: Path | None
    card_count: int


def _existing(db):
    db=Path(db).expanduser().resolve()
    if not db.is_file():
        raise MigrationError("기존 DB 파일을 지정하세요.")
    return db


def _inspect(conn):
    version=schema_version(conn)
    if version not in (7,8):
        raise MigrationError("v7 DB가 필요합니다. 이전 마이그레이션을 먼저 수행하세요.")
    integrity(conn,version=version)
    if not card_schema_complete(conn):
        raise MigrationError("카드 및 할당 제약조건을 확인하세요.")
    if version==7:
        objects={tuple(r) for r in conn.execute("SELECT type,name FROM sqlite_schema")}
        if objects & CARD_STATE_OBJECTS or ("table","rfid_cards_new") in objects:
            raise MigrationError("일부 v8 객체가 이미 존재합니다. DB를 확인하세요.")
        if conn.execute("""SELECT 1 FROM rfid_cards
            GROUP BY branch_id,upper(trim(uid,char(32)||char(9)||char(13)||char(10)))
            HAVING count(*)>1 LIMIT 1""").fetchone():
            raise MigrationError("대소문자·공백 정규화 후 중복 UID가 존재합니다. 자동 병합하지 않습니다.")
        columns=tuple(r[1] for r in conn.execute("PRAGMA table_xinfo(rfid_cards)"))
        if columns!=("card_id","branch_id","uid","card_number","status","created_at","updated_at"):
            raise MigrationError("카드 테이블에 예상하지 못한 컬럼이 있습니다. 수동 검토가 필요합니다.")
    return version,conn.execute("SELECT count(*) FROM rfid_cards").fetchone()[0]


def check_migration(db):
    with closing(get_connection(_existing(db),read_only=True)) as conn:
        conn.execute("BEGIN")
        return _inspect(conn)


def _ident(name):
    return '"' + name.replace('"','""') + '"'


def _rebuild(conn):
    # Preserve all original views and triggers that reference rfid_cards;
    # leave other schema/data untouched. SQLite validates references on rename.
    objects=[tuple(r) for r in conn.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE sql IS NOT NULL ORDER BY rowid")]
    related=[(kind,name,sql) for kind,name,table,sql in objects
             if kind in ("trigger","view") and (table=="rfid_cards" or
                re.search(r"\brfid_cards\b",sql,re.I))]
    indexes=[sql for kind,name,table,sql in objects if kind=="index" and table=="rfid_cards"]
    expected={"v_card_registry","cards_identity_no_update","assignment_valid_insert","cards_close_assignment_first"}
    if not expected <= {n for _,n,_ in related}:
        raise MigrationError("카드 관련 필수 객체가 누락되었습니다.")
    # Unknown dependent objects may make ALTER fail; transaction rolls back,
    # rather than silently dropping a custom object.
    before=tuple(tuple(r) for r in conn.execute("SELECT * FROM rfid_cards ORDER BY card_id"))
    for kind,name,_ in sorted(related,key=lambda x:x[0]!="trigger"):
        conn.execute(f"DROP {kind.upper()} {_ident(name)}")
    conn.execute(CARD_TABLE_SQL)
    conn.execute("INSERT INTO rfid_cards_new SELECT * FROM rfid_cards")
    conn.execute("DROP TABLE rfid_cards")
    conn.execute("ALTER TABLE rfid_cards_new RENAME TO rfid_cards")
    for sql in indexes:
        conn.execute(sql)
    for kind,name,sql in sorted(related,key=lambda x:x[0]!="view"):
        conn.execute(CLOSE_GUARD_SQL if name=="cards_close_assignment_first" else sql)
    for sql in CARD_STATE_SQL:
        conn.execute(sql)
    after=tuple(tuple(r) for r in conn.execute("SELECT * FROM rfid_cards ORDER BY card_id"))
    if before!=after:
        raise MigrationError("카드 원본 데이터 보존 검증 실패.")


def migrate(db,*,backup=None):
    db=_existing(db)
    with instance_lock(db.with_name(db.name+".rfid-launcher.lock")), closing(get_connection(db)) as conn:
        # Required only during parent-table rebuild. Never disable FK in app
        # connections. Explicit foreign_key_check before commit and re-enable.
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            version,count=_inspect(conn)
            if version==8:
                conn.rollback()
                return CardStateMigrationResult(False,None,count)
            target=(Path(backup).expanduser().absolute() if backup else db.with_name(
                db.stem+".pre_v8_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"_"+uuid4().hex[:8]+".db"))
            _backup(db,target,version=7)
            _rebuild(conn)
            conn.execute("PRAGMA user_version=8")
            integrity(conn,version=8)
            if not card_schema_complete(conn):
                raise MigrationError("v8 카드 스키마 검사 실패.")
            conn.commit()
            return CardStateMigrationResult(True,target,count)
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
