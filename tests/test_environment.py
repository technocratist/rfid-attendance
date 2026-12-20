import sqlite3
import sys


def test_python_version():
    """Python 3.12 이상인지 검사한다."""

    assert sys.version_info >= (3, 12)


def test_sqlite_version():
    """SQLite 3.38.0 이상인지 검사한다."""

    assert sqlite3.sqlite_version_info >= (3, 38, 0)


def test_sqlite_connection():
    """SQLite 데이터베이스 연결을 검사한다."""

    conn = sqlite3.connect(":memory:") # :memory:는 디스크에 .db 파일을 생성하지 않고 메모리상에서 SQLite 데이터베이스를 생성하는 방식입니다. 테스트 용도로 유용합니다.

    try:
        result = conn.execute("SELECT 1").fetchone()

        assert result == (1,)

    finally:
        conn.close()