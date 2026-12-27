"""Local singleton admin authentication and session lifecycle.

Auth writes are serialized briefly with BEGIN IMMEDIATE so parallel GUI
instances cannot bypass the failed-attempt counter. No secret in logs.
"""
from contextlib import closing, contextmanager
import sqlite3
import time
from uuid import uuid4

from app.database.connection import get_connection
from app.infrastructure.password_hasher import (hash_password, verify_password,
                                                 validate_new_password, check_hash_format)
from app.models.audit import AuditActor
from app.models.auth import (MAX_FAILURES, LOCK_SECONDS, AuthError, AuthUnavailable,
                             AuthSetupRequired, InvalidPassword, LoginLocked,
                             SessionRequired, PasswordPolicyError, AdminSession, AuthThrottle)
from app.repositories.admin_repository import AdminRepository
from app.services.audit_service import AuditService


class AuthService:
    def __init__(self, db_path, branch_code=None, *, now=time.time):
        self._db = db_path
        self._now = now
        self._session = None
        self._session_hash = None
        with self._connection() as repo:
            self.branch_id = repo.branch_id(branch_code)

    @contextmanager
    def _connection(self, *, write=False):
        try:
            with closing(get_connection(self._db, read_only=not write)) as conn:
                if conn.execute("PRAGMA user_version").fetchone()[0] != 1:
                    raise AuthUnavailable("지원하지 않는 DB 스키마입니다.")
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                try:
                    yield AdminRepository(conn)
                    if write:
                        conn.commit()
                except BaseException:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
        except AuthError:
            raise
        except (sqlite3.Error, OSError, RuntimeError, ValueError):
            raise AuthUnavailable("인증 DB 처리 실패: 파일, 권한 또는 잠금 상태를 확인하세요.") from None

    def _active_credential(self, repo):
        if repo.conn.execute("SELECT 1 FROM branches WHERE branch_id=?", (self.branch_id,)).fetchone() is None:
            raise AuthUnavailable("인증 작업 지점이 존재하지 않습니다.")
        admin = repo.get_admin()
        if admin is None:
            raise AuthSetupRequired("최초 관리자 비밀번호 설정이 필요합니다.")
        if not admin.is_active:
            raise AuthUnavailable("관리자 계정이 비활성 상태입니다.")
        check_hash_format(admin.password_hash)
        return admin

    def check_ready(self):
        with self._connection() as repo:
            self._active_credential(repo)
            repo.throttle()

    def check_initializable(self):
        with self._connection() as repo:
            if repo.get_admin() is not None or repo.other_active_exists():
                raise AuthUnavailable("이미 관리자 계정이 존재합니다. 초기 설정으로 덮어쓰지 않습니다.")

    def initialize(self, password):
        """Operator CLI only; refuses existing admin or a different active admin."""
        encoded = hash_password(password)
        with self._connection(write=True) as repo:
            if repo.get_admin() is not None or repo.other_active_exists():
                raise AuthUnavailable("이미 관리자 계정이 존재합니다. 초기 설정으로 덮어쓰지 않습니다.")
            admin_id = str(uuid4())
            audit = AuditService(repo.conn, self.branch_id, AuditActor.system())
            with audit.track("admin_users", admin_id, "CREATE", "최초 관리자 계정 설정"):
                repo.insert_admin(admin_id, encoded)
            # Do not reset a potentially corrupt pre-existing limiter silently.
            repo.throttle()
            repo.set_throttle(AuthThrottle())
        return admin_id

    def _attempt_state(self, repo):
        state = repo.throttle()
        now = int(self._now())
        if state.locked_until > now:
            raise LoginLocked(state.locked_until - now)
        if state.locked_until:
            state = AuthThrottle()
        return state

    def _record_failure(self, repo, state):
        count = state.failures + 1
        if count >= MAX_FAILURES:
            until = int(self._now()) + LOCK_SECONDS
            repo.set_throttle(AuthThrottle(MAX_FAILURES, until))
            return LoginLocked(LOCK_SECONDS)
        repo.set_throttle(AuthThrottle(count, 0))
        return InvalidPassword("비밀번호가 올바르지 않습니다.")

    def login(self, password):
        self.logout()
        error = None
        with self._connection(write=True) as repo:
            admin = self._active_credential(repo)
            state = self._attempt_state(repo)
            if verify_password(password, admin.password_hash):
                repo.set_throttle(AuthThrottle())
            else:
                error = self._record_failure(repo, state)
        # Failures are raised AFTER commit so the limiter cannot roll back.
        if error is not None:
            raise error
        self._session = AdminSession(admin.admin_id, admin.display_name, self.branch_id)
        self._session_hash = admin.password_hash
        return self._session

    def logout(self):
        self._session = None
        self._session_hash = None

    def _assert_current(self, repo):
        if self._session is None:
            raise SessionRequired("관리자 로그인이 필요합니다.")
        admin = repo.get_admin()
        branch = repo.conn.execute("SELECT 1 FROM branches WHERE branch_id=?", (self.branch_id,)).fetchone()
        if (admin is None or not admin.is_active or branch is None
                or admin.admin_id != self._session.admin_id or admin.password_hash != self._session_hash):
            self.logout()
            raise SessionRequired("계정 정보가 변경되었습니다. 다시 로그인하세요.")
        return admin

    def require_session(self):
        try:
            with self._connection() as repo:
                self._assert_current(repo)
        except AuthError:
            self.logout()
            raise
        return self._session

    def change_password(self, current, new):
        self.require_session()
        normalized_new = validate_new_password(new)
        # Expensive derivation of the new password happens before the write lock.
        encoded = hash_password(normalized_new)
        error = None
        try:
            with self._connection(write=True) as repo:
                admin = self._assert_current(repo)
                state = self._attempt_state(repo)
                if not verify_password(current, admin.password_hash):
                    error = self._record_failure(repo, state)
                elif validate_new_password(current) == normalized_new:
                    repo.set_throttle(AuthThrottle())
                    error = PasswordPolicyError("현재 비밀번호와 다른 비밀번호를 사용하세요.")
                else:
                    audit = AuditService(repo.conn, self.branch_id, AuditActor.admin(admin.admin_id))
                    with audit.track("admin_users", admin.admin_id, "UPDATE", "관리자 비밀번호 변경"):
                        repo.update_password(admin.admin_id, admin.password_hash, encoded)
                    repo.set_throttle(AuthThrottle())
        except AuthUnavailable:
            # When commit status is uncertain, do not keep a potentially stale session.
            self.logout()
            raise
        if error is not None:
            raise error
        self.logout()
