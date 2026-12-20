"""STEP 03: 기존 SQLite DB 연결 및 스키마 검증 테스트."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3


# scripts/ 폴더가 아닌 프로젝트 루트를 기준으로 기본 DB 경로를 결정한다.
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "attendance.db"

EXPECTED_SCHEMA_VERSION = 1

# 기존 RFID SQLite Schema v1.0에서 필수로 정의한 테이블과 View.
EXPECTED_TABLES = {
    "branches", "devices", "admin_users", "employees", "rfid_cards",
    "card_assignments", "attendance_events", "attendance_records",
    "attendance_event_reviews", "break_records", "employment_terms",
    "work_schedules", "work_day_status", "minimum_wages",
    "weekly_allowances", "payroll", "payroll_items", "audit_logs",
    "app_settings", "sync_outbox",
}
EXPECTED_VIEWS = {
    "v_attendance_summary",
    "v_card_registry",
    "v_latest_final_payroll",
}


def get_object_names(conn: sqlite3.Connection, object_type: str) -> set[str]:
    """SQLite 내부 스키마에서 테이블 또는 View 이름을 조회한다."""
    cursor = conn.execute(
        """
        SELECT name
        FROM sqlite_master
        WHERE type = ?
          AND name NOT GLOB 'sqlite_*'
        ORDER BY name
        """,
        (object_type,),
    )

    # fetchall()은 조회된 모든 레코드를 반환한다.
    return {row[0] for row in cursor.fetchall()}


def test_database(db_path: Path) -> bool:
    """기존 DB를 읽기 전용으로 연결하고 검증한다."""
    db_path = db_path.expanduser().resolve()

    print("=" * 60)
    print("SQLite Database Connection Test")
    print("=" * 60)
    print(f"Database: {db_path}")

    # DB 파일 존재 여부 확인
    if not db_path.is_file():
        print("[FAIL] DB 파일이 존재하지 않습니다.")
        return False

    print("[OK] DB 파일 존재 확인")

    try:
        # 읽기 전용 모드로 SQLite 연결
        db_uri = db_path.as_uri() + "?mode=ro"

        with closing(sqlite3.connect(db_uri, uri=True)) as conn:

            print("[OK] SQLite 연결 성공")

            # 외래키 제약조건 활성화
            conn.execute("PRAGMA foreign_keys = ON")

            # 스키마 버전 확인
            schema_version = conn.execute(
                "PRAGMA user_version"
            ).fetchone()[0]

            print(f"Schema version: {schema_version}")

            # 테이블 및 View 조회
            tables = get_object_names(conn, "table")
            views = get_object_names(conn, "view")

            # 누락된 테이블 및 View 확인
            missing_tables = EXPECTED_TABLES - tables
            missing_views = EXPECTED_VIEWS - views

            success = True

            if schema_version != EXPECTED_SCHEMA_VERSION:
                print("[FAIL] 스키마 버전 불일치")
                success = False
            else:
                print("[OK] 스키마 버전 일치")

            if missing_tables:
                print(f"[FAIL] 누락 테이블: {sorted(missing_tables)}")
                success = False
            else:
                print(f"[OK] 필수 테이블 {len(EXPECTED_TABLES)}개 확인")

            if missing_views:
                print(f"[FAIL] 누락 View: {sorted(missing_views)}")
                success = False
            else:
                print(f"[OK] 필수 View {len(EXPECTED_VIEWS)}개 확인")

            print("=" * 60)

            if success:
                print("RESULT: PASS")
            else:
                print("RESULT: FAIL")

            return success

    except sqlite3.Error as e:
        print(f"[FAIL] SQLite 오류: {e}")
        return False


def main() -> int:
    """명령행 인수를 처리하고 DB 연결 테스트를 실행한다."""

    parser = argparse.ArgumentParser(
        description="SQLite DB 연결 및 스키마 검증"
    )

    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="테스트할 SQLite DB 파일 경로",
    )

    args = parser.parse_args()

    success = test_database(args.db)

    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())