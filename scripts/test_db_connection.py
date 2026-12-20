
import sqlite3
from pathlib import Path
from contextlib import closing


# 프로젝트 루트 디렉터리
BASE_DIR = Path(__file__).resolve().parent.parent

# SQLite DB 파일 경로
DB_PATH = BASE_DIR / "data" / "attendance.db"


# 데이터베이스 파일 존재 여부 검사
if not DB_PATH.exists():
    raise FileNotFoundError(
        f"데이터베이스 파일이 없습니다: {DB_PATH}"
    )


# 읽기 전용으로 기존 데이터베이스에 연결
# 연결 종료까지 자동 처리
with closing(
    sqlite3.connect(
        DB_PATH.as_uri() + "?mode=ro",
        uri=True
    )
) as conn:

    # SQL 실행 객체 생성
    cursor = conn.cursor()

    # 데이터베이스 스키마 버전 조회
    cursor.execute("PRAGMA user_version;")

    version = cursor.fetchone()[0]

    print(f"DB Path: {DB_PATH}")
    print(f"Schema Version: {version}")

    # 전체 사용자 테이블 목록 조회
    cursor.execute(
        """
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
          AND name NOT LIKE 'sqlite_%'
        ORDER BY name;
        """
    )

    tables = cursor.fetchall()

    print(f"\nTotal Tables: {len(tables)}")
    print("-" * 40)

    for table in tables:
        print(table[0])

    print("-" * 40)
    print("Database connection: SUCCESS")