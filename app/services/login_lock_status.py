"""Read-only projection of the persisted login limiter for the login UI.

This never attempts authentication, clears the limiter, extends a lock, or
writes an audit event. AuthService.login remains the authority at submission.
"""
from contextlib import closing
import sqlite3
import time

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.models.auth import AuthError, AuthUnavailable
from app.repositories.admin_repository import AdminRepository


def remaining_login_lock_seconds(db_path, *, now=time.time):
    # Use the same Unix-second comparison as AuthService._attempt_state.
    # Never derive the lock from a hard-coded local countdown.
    try:
        with closing(get_connection(db_path, read_only=True)) as conn:
            if not supports_attendance_schema(conn):
                raise AuthUnavailable("지원하지 않는 DB 스키마입니다.")
            state = AdminRepository(conn).throttle()
            return max(0, state.locked_until - int(now()))
    except AuthError:
        raise
    except (sqlite3.Error, OSError, RuntimeError, ValueError, TypeError, OverflowError):
        raise AuthUnavailable("로그인 제한 상태를 확인할 수 없습니다. DB 상태를 확인하세요.") from None
