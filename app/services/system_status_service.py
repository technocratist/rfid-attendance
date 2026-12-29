"""Read-only operational metadata, independent of Tk and attendance writes."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import sqlite3
import time

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.services.backup_service import BackupError, SCHEMA_VERSION, list_snapshots


@dataclass(frozen=True)
class SystemStatus:
    checked_at: int
    db_state: str
    schema_version: int | None
    backup_state: str
    last_backup_at: datetime | None = None
    suspicious_backups: int = 0
    db_error: str | None = None
    backup_error: str | None = None


class SystemStatusService:
    """A point-in-time check, not a background monitor or integrity check.

    Only operational metadata is returned. The admin screen is gated by the
    existing controller; no employee/account data is read here.
    """

    def __init__(self, db_path, backup_dir=None, *, now=time.time):
        self.db_path = Path(db_path)
        self.backup_dir = backup_dir
        self.now = now

    def load(self):
        version = None
        db_error = None
        try:
            with closing(get_connection(self.db_path, read_only=True)) as conn:
                # A real database/header/schema read, not just sqlite3.connect().
                value = int(conn.execute("PRAGMA user_version").fetchone()[0])
                conn.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone()
                supported = supports_attendance_schema(conn)
            version = value
            db_state = "CONNECTED"
            if not supported:
                db_state = "SCHEMA_MISMATCH"
                db_error = "DB 스키마 버전 불일치"
        except FileNotFoundError:
            db_state, db_error = "ERROR", "DB 파일을 찾을 수 없습니다."
        except (sqlite3.Error, OSError, RuntimeError, ValueError):
            db_state, db_error = "ERROR", "DB 조회 실패 · 파일, 권한 및 연결 상태를 확인하세요."

        # Independently check backup metadata, even if the DB cannot be opened.
        # This existing API ignores incomplete staging directories, isolates
        # sources by resolved DB path, never creates a backup and never restores.
        last_backup_at = None
        suspicious = 0
        backup_error = None
        try:
            snapshots, suspicious = list_snapshots(self.db_path, self.backup_dir)
            if snapshots:
                last_backup_at = datetime.fromisoformat(snapshots[0].created_at)
            if suspicious:
                backup_state = "WARNING"
                backup_error = f"백업 메타데이터 확인 필요: {suspicious}개"
            else:
                backup_state = "AVAILABLE" if snapshots else "NONE"
        except (BackupError, OSError, RuntimeError, ValueError):
            backup_state = "ERROR"
            backup_error = "백업 목록 조회 실패 · 경로 및 접근 권한을 확인하세요."
        return SystemStatus(int(self.now()), db_state, version, backup_state,
                            last_backup_at, suspicious, db_error, backup_error)
