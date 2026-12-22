"""공통 SQLite 연결 모듈 (기존 DB 파일 전용)."""

from pathlib import Path
import sqlite3
import sys
from time import sleep

# Windows WAL shared-memory mapping teardown may briefly outlive process exit.
# Only retry the exact extended SQLite result SQLITE_IOERR_TRUNCATE during
# connection initialization. Delays total three seconds; never retry a SQL
# business transaction, a COMMIT, or a generic IOERR.
_IS_WINDOWS = sys.platform == "win32"
_TRUNCATE_RETRY_DELAYS = (0.05, 0.10, 0.20, 0.40, 0.75, 1.00, 0.50)


# connection.py -> database -> app -> 프로젝트 루트
BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = BASE_DIR / "data" / "attendance.db"


def get_connection(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    read_only: bool = False,
) -> sqlite3.Connection:
    """기존 DB 연결을 생성한다. 호출자가 연결 및 트랜잭션을 관리한다."""

    # 파일이 존재하지 않으면 새 빈 DB를 생성하지 않는다.
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"SQLite DB 파일이 없습니다: {path}")

    if sqlite3.sqlite_version_info < (3, 38, 0):
        raise RuntimeError("SQLite 3.38.0 이상이 필요합니다.")

    # The first connection after an abrupt exit can encounter a transient
    # Windows WAL/SHM truncate failure. Reopen from scratch on that exact
    # error only, after the failed initialization has closed its handle.
    for attempt in range(len(_TRUNCATE_RETRY_DELAYS) + 1):
        try:
            return _open_once(path, read_only=read_only)
        except sqlite3.OperationalError as exc:
            if (not _IS_WINDOWS
                    or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_IOERR_TRUNCATE
                    or attempt == len(_TRUNCATE_RETRY_DELAYS)):
                raise
            sleep(_TRUNCATE_RETRY_DELAYS[attempt])


def _open_once(path: Path, *, read_only: bool) -> sqlite3.Connection:
    # ro: 읽기 전용 / rw: 기존 파일의 읽기·쓰기 허용.
    mode = "ro" if read_only else "rw"

    # isolation_level=None: 자동 BEGIN 없이 Service에서 명시적으로
    # BEGIN IMMEDIATE / commit() / rollback()을 관리할 수 있다.
    # Python 3.12 이상에서 동작 정책을 명확하게 지정한다.
    conn = sqlite3.connect(
        f"{path.as_uri()}?mode={mode}",
        uri=True,
        timeout=5.0,
        isolation_level=None,
        autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL,
    )

    try:
        # 조회 결과를 컬럼명으로 접근할 수 있도록 설정한다.
        # 예: row["name"], row["employee_id"]
        conn.row_factory = sqlite3.Row

        # SQLite 연결마다 필요한 설정을 적용한다.
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")

        if read_only:
            conn.execute("PRAGMA query_only = ON")
        else:
            conn.execute("PRAGMA synchronous = FULL")

        # sqlite3.connect() and query_only can be lazy: on Windows trigger a
        # real header/schema read here so a read-only startup also benefits
        # from the safe, bounded connection retry. No attendance SQL is run.
        if _IS_WINDOWS:
            conn.execute("PRAGMA user_version").fetchone()

        # WAL 모드는 기존 스키마 초기화 시 설정한다.
        # 조회 모듈에서는 journal_mode를 임의 변경하지 않는다.
        return conn

    except Exception:
        conn.close()
        raise
