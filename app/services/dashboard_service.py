"""Authenticated, short-lived read-only dashboard service."""
from contextlib import closing
import sqlite3
import time

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.repositories.dashboard_repository import DashboardRepository
from app.repositories.settings_repository import SettingsRepository
from app.models.auth import SessionRequired


class DashboardUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("요약 조회 실패 · DB 상태 및 설정을 확인한 후 다시 조회하세요.")


class DashboardService:
    def __init__(self, db_path, auth, *, now=time.time):
        self._db = db_path
        self._auth = auth
        self._now = now

    def load(self):
        # No caller-supplied branch override; auth failure happens before summary DB access.
        session = self._auth.require_session()
        try:
            as_of = int(self._now())
            with closing(get_connection(self._db, read_only=True)) as conn:
                conn.execute("BEGIN")
                try:
                    if not supports_attendance_schema(conn):
                        raise RuntimeError("Unsupported schema")
                    maximum = SettingsRepository(conn).positive_int("review_session_max_seconds")
                    summary = DashboardRepository(conn).summary(session.branch_id, as_of, maximum)
                finally:
                    if conn.in_transaction:
                        conn.rollback()
        except (sqlite3.Error, OSError, RuntimeError, ValueError, TypeError, OverflowError):
            raise DashboardUnavailable() from None
        # Authorization can change while a read is running. Never return a
        # snapshot to a different (or no longer valid) session.
        if self._auth.require_session() is not session:
            raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        return summary
