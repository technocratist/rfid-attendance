"""Local administrator registration and username-based authentication/session lifecycle.

Auth writes are serialized briefly with BEGIN IMMEDIATE so parallel GUI
instances cannot bypass the failed-attempt counter. No secret in logs.
"""
from contextlib import closing, contextmanager, nullcontext
import math
import sqlite3
import sys
import time
from threading import local
from uuid import uuid4

from app.database.connection import get_connection
from app.database.auth_write_gate import auth_write_gate, AuthWriteGateError
from app.database.schema_versions import schema_version, supports_attendance_schema, ROLE_SCHEMA_VERSIONS
from app.infrastructure.password_hasher import (hash_password, verify_password,
                                                 validate_new_password, check_hash_format,
                                                 PREFIX, SALT_BYTES, DIGEST_BYTES)
from app.models.audit import AuditActor
from app.models.auth import (ADMIN_USERNAME, MAX_FAILURES, LOCK_SECONDS, AuthError, AuthUnavailable,
                             AuthSetupRequired, InvalidPassword, LoginLocked,
                             SessionRequired, PasswordPolicyError, AdminSession, AuthThrottle,
                             AdminAccount, DuplicateAdminUsername, RegistrationClosed,
                             RegistrationInputError, AdminAccountConflict, AdminAccountError,
                             AdminAccountNotFound, AdminAccountNotUsable, LastActiveAdminError,
                             SessionExpired, DEFAULT_IDLE_TIMEOUT_SECONDS, validate_idle_timeout_seconds,
                             SUPER_ADMIN, ADMIN, AdminPermissionDenied, SuperAdminProtected)
from app.repositories.admin_repository import AdminRepository
from app.services.audit_service import AuditService
from app.services import auth_audit
from app.services.admin_registration_policy import (
    normalize_username, normalize_display_name, validate_registration_password,
)


_MISSING = object()
# Synthetic, format-valid credential for unknown/disabled IDs. Its comparison
# result is NEVER authorization; it only runs the same KDF for valid inputs.
_DUMMY_HASH = f"{PREFIX}$" + "00" * SALT_BYTES + "$" + "00" * DIGEST_BYTES
_INVALID_LOGIN = "아이디 또는 비밀번호가 올바르지 않습니다."

# Keep acquisition retries separate from business SQL. A normal five-second
# SQLite wait must not consume the entire retry-start budget.
_AUTH_ENTRY_RETRY_DELAYS = (0.05, 0.10, 0.20, 0.40, 0.80, 1.0, 1.0, 1.0, 1.0, 1.0)
_AUTH_ENTRY_RETRY_WINDOW = 8.0
_AUTH_BUSY_TIMEOUT_MS = 5000
_AUTH_TRUNCATE_RETRY_DELAYS = (0.05, 0.10, 0.20)
_AUTH_TRUNCATE_RETRY_WINDOW = 2.0


class AuthService:
    def __init__(self, db_path, branch_code=None, *, now=time.time,
                 monotonic=time.monotonic, idle_timeout_seconds=DEFAULT_IDLE_TIMEOUT_SECONDS,
                 require_role_schema=False):
        self._idle_timeout_seconds = validate_idle_timeout_seconds(idle_timeout_seconds)
        self._require_roles = require_role_schema
        self._db = db_path
        self._now = now  # wall time only for login metadata / persistent limiter
        self._monotonic = monotonic
        self._last_activity = None
        self._session = None
        self._session_hash = None
        self._session_revision = None
        self._audit_context = local()
        self.last_logout_audit_failed = False
        with self._connection() as repo:
            self.branch_id = repo.branch_id(branch_code)

    @property
    def db_path(self):
        """Database bound to this authentication context."""
        return self._db

    @contextmanager
    def _connection(self, *, write=False):
        # Session revocation can occur while a protected DB operation still
        # holds BEGIN IMMEDIATE. Defer only its terminal audit until the
        # outer connection has closed; never acquire a second write lock.
        state = self._audit_context
        depth = getattr(state, "depth", 0)
        state.depth = depth + 1
        try:
            with self._db_connection(write=write) as repo:
                yield repo
        finally:
            state.depth = depth
            if depth == 0:
                pending = getattr(state, "pending", ())
                state.pending = []
                for session, reason in pending:
                    self._write_session_end(session, reason)

    def _open_write_transaction(self, *, started=None):
        """Open under the process-local gate; never replay business SQL."""
        if started is None:
            started = time.monotonic()
        gate_wait_ms = int((time.monotonic() - started) * 1000)
        for attempt in range(len(_AUTH_ENTRY_RETRY_DELAYS) + 1):
            conn = None
            phase = "open"
            try:
                conn = get_connection(self._db, read_only=False)
                # The connection factory has its own open-time timeout.
                # Limit BEGIN's wait to the remaining acquisition budget,
                # then restore the factory's normal timeout for business SQL.
                remaining_ms = max(0, int(
                    (_AUTH_ENTRY_RETRY_WINDOW - (time.monotonic() - started)) * 1000))
                entry_timeout = min(_AUTH_BUSY_TIMEOUT_MS, remaining_ms)
                phase = "configure"
                if entry_timeout != _AUTH_BUSY_TIMEOUT_MS:
                    conn.execute(f"PRAGMA busy_timeout={entry_timeout}")
                phase = "begin"
                conn.execute("BEGIN IMMEDIATE")
                phase = "restore_timeout"
                if entry_timeout != _AUTH_BUSY_TIMEOUT_MS:
                    conn.execute(f"PRAGMA busy_timeout={_AUTH_BUSY_TIMEOUT_MS}")
                return conn
            except BaseException as exc:
                # No operation has been yielded. Closing also rolls back
                # a successful BEGIN if restoring the timeout failed.
                if conn is not None:
                    conn.close()
                code = getattr(exc, "sqlite_errorcode", None)
                delays, window = (), 0.0
                if isinstance(exc, sqlite3.OperationalError) and phase in ("open", "begin"):
                    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_BUSY_RECOVERY):
                        delays, window = _AUTH_ENTRY_RETRY_DELAYS, _AUTH_ENTRY_RETRY_WINDOW
                    elif (phase == "begin" and sys.platform == "win32"
                          and code == sqlite3.SQLITE_IOERR_TRUNCATE):
                        # The factory already handles TRUNCATE during open.
                        delays, window = _AUTH_TRUNCATE_RETRY_DELAYS, _AUTH_TRUNCATE_RETRY_WINDOW
                elapsed = time.monotonic() - started
                if attempt < len(delays) and elapsed + delays[attempt] < window:
                    time.sleep(delays[attempt])
                    # A suspended process may wake after the deadline.
                    if time.monotonic() - started < window:
                        continue
                    elapsed = time.monotonic() - started
                if isinstance(exc, sqlite3.Error) and type(code) is int:
                    error = AuthUnavailable("인증 DB 처리 실패: 파일, 권한 또는 잠금 상태를 확인하세요.")
                    error.add_note(f"auth_db_stage=write_entry; sqlite_errorcode={code}; "
                                   f"phase={phase}; attempts={attempt + 1}; "
                                   f"elapsed_ms={int(elapsed * 1000)}; gate_wait_ms={gate_wait_ms}")
                    raise error from None
                raise

    @contextmanager
    def _db_connection(self, *, write=False):
        stage = "write_gate" if write else "read_open"
        try:
            started = time.monotonic() if write else None
            gate = (auth_write_gate(self._db, timeout=_AUTH_ENTRY_RETRY_WINDOW)
                    if write else nullcontext())
            # SQLite still owns all durability and cross-process locking.
            # Serialize same-process writers BEFORE opening a SQLite handle,
            # and do not let the next writer open until close() has returned.
            with gate:
                stage = "write_entry" if write else "read_open"
                with closing(self._open_write_transaction(started=started) if write
                             else get_connection(self._db, read_only=True)) as conn:
                    stage = "schema_check"
                    version = schema_version(conn)
                    if not supports_attendance_schema(conn):
                        raise AuthUnavailable("지원하지 않는 DB 스키마입니다.")
                    if self._require_roles and version not in ROLE_SCHEMA_VERSIONS:
                        raise AuthUnavailable("관리자 권한 DB 마이그레이션(v2)이 필요합니다.")
                    try:
                        if version in ROLE_SCHEMA_VERSIONS:
                            counts = conn.execute("""SELECT count(*),
                                coalesce(sum(role='SUPER_ADMIN' AND is_active=1 AND deleted_at IS NULL),0)
                                FROM admin_users""").fetchone()
                            if counts[0] and counts[1] != 1:
                                raise AuthUnavailable("최고 관리자 계정 무결성 오류입니다.")
                        stage = "operation"
                        yield AdminRepository(conn)
                        if write:
                            stage = "commit"
                            conn.commit()
                    except BaseException:
                        if conn.in_transaction:
                            conn.rollback()
                        raise
        except AuthWriteGateError as exc:
            error = AuthUnavailable("인증 DB 처리 실패: 파일, 권한 또는 잠금 상태를 확인하세요.")
            error.add_note(f"auth_db_stage=write_gate; reason={exc.reason}; "
                           f"elapsed_ms={exc.elapsed_ms}")
            raise error from None
        except AuthError:
            raise
        except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
            # Preserve a safe diagnostic for traceback without exposing SQL,
            # filenames, credentials or the raw exception message to users.
            error = AuthUnavailable("인증 DB 처리 실패: 파일, 권한 또는 잠금 상태를 확인하세요.")
            code = getattr(exc, "sqlite_errorcode", None)
            if isinstance(exc, sqlite3.Error) and type(code) is int:
                error.add_note(f"auth_db_stage={stage}; sqlite_errorcode={code}")
            raise error from None

    def enforce_role_schema(self):
        """Live administrator entrypoint must not silently run legacy v1 privileges."""
        self._require_roles = True
        with self._connection():
            pass

    @staticmethod
    def _require_manager(session):
        # Legacy v1 is available only for existing maintenance API compatibility;
        # live GUI enforces v2 before login.
        if session.role is not None and session.role != SUPER_ADMIN:
            raise AdminPermissionDenied()
        return session

    def require_manager(self, *, expected_session=None):
        return self._require_manager(self.require_session(expected_session=expected_session))

    def _require_branch(self, repo):
        if repo.conn.execute("SELECT 1 FROM branches WHERE branch_id=?", (self.branch_id,)).fetchone() is None:
            raise AuthUnavailable("인증 작업 지점이 존재하지 않습니다.")

    def _legacy_login_credential(self, repo):
        """Compatibility path for old Python callers supplying only a password."""
        self._require_branch(repo)
        credential = repo.get_credential_by_username(ADMIN_USERNAME)
        if credential is None:
            self._assert_legacy_initializable(repo)
            raise AuthSetupRequired("최초 관리자 비밀번호 설정이 필요합니다.")
        if not credential.account.is_active:
            raise AuthUnavailable("관리자 계정이 비활성 상태입니다.")
        check_hash_format(credential.password_hash)
        return credential

    def check_ready(self):
        """UI readiness: at least one active account with a supported credential."""
        with self._connection() as repo:
            self._require_branch(repo)
            repo.throttle()
            if repo.count_accounts() == 0:
                raise AuthSetupRequired("최초 관리자 계정 설정이 필요합니다.")
            if any(self._is_supported_account(repo, account)
                   for account in repo.list_accounts(active_only=True)):
                return
            raise AuthUnavailable("로그인 가능한 활성 관리자 계정이 없습니다. 운영자 확인이 필요합니다.")

    @staticmethod
    def _is_supported_account(repo, account):
        """Usable named-login syntax and supported stored credential format.

        This is a format check, not knowledge of the user's actual password.
        The actor is separately authenticated; candidates need not be active
        yet because activation also uses this guard.
        """
        try:
            if normalize_username(account.username) != account.username.lower():
                return False
            credential = repo.get_credential_by_id(account.admin_id)
            if credential is None:
                return False
            check_hash_format(credential.password_hash)
            return True
        except (RegistrationInputError, AuthUnavailable):
            return False

    def _assert_legacy_initializable(self, repo):
        # Legacy operator-only CLI may still initialize alongside old inactive
        # fixture rows with unsupported hashes (existing behavior). Any real
        # supported account, even inactive, closes this path. No overwrites.
        self._require_branch(repo)
        if repo.role_schema and repo.count_accounts() != 0:
            raise AuthUnavailable("이미 관리자 계정이 존재합니다. 초기 설정으로 덮어쓰지 않습니다.")
        if repo.get_admin() is not None or repo.other_active_exists():
            raise AuthUnavailable("이미 관리자 계정이 존재합니다. 초기 설정으로 덮어쓰지 않습니다.")
        for account in repo.list_accounts():
            credential = repo.get_credential_by_id(account.admin_id)
            if credential is None:
                raise AuthUnavailable("관리자 계정 상태를 다시 확인하세요.")
            # A row could change during the read-only preflight; the write
            # phase repeats the entire check under BEGIN IMMEDIATE.
            if credential.account.is_active:
                raise AuthUnavailable("이미 관리자 계정이 존재합니다. 초기 설정으로 덮어쓰지 않습니다.")
            try:
                check_hash_format(credential.password_hash)
            except AuthUnavailable:
                continue  # Preserve compatibility with inactive old fixture rows only.
            raise AuthUnavailable("이미 관리자 계정이 존재합니다. 초기 설정으로 덮어쓰지 않습니다.")

    def check_initializable(self):
        """Legacy console setup preflight; not the public signup policy."""
        with self._connection() as repo:
            self._assert_legacy_initializable(repo)

    def initialize(self, password):
        """Existing local operator CLI, fixed admin username."""
        encoded = hash_password(password)
        with self._connection(write=True) as repo:
            self._assert_legacy_initializable(repo)
            admin_id = str(uuid4())
            audit = AuditService(repo.conn, self.branch_id, AuditActor.system())
            with audit.track("admin_users", admin_id, "CREATE", "최초 관리자 계정 설정"):
                repo.insert_admin(admin_id, encoded)
            # Do not reset a potentially corrupt pre-existing limiter silently.
            repo.throttle()
            repo.set_throttle(AuthThrottle())
        return admin_id

    # ---- STEP 18.2: account registration for the upcoming GUI ----

    def can_register_first_admin(self) -> bool:
        """Public registration is available only for a genuinely empty account table.

        This is a UI hint, not authorization for a later write. Corrupt or
        inaccessible DB/settings raise AuthUnavailable rather than allowing signup.
        """
        with self._connection() as repo:
            self._require_branch(repo)
            if repo.count_accounts() != 0:
                return False
            repo.throttle()
            return True

    def _assert_first_registration_open(self, repo):
        self._require_branch(repo)
        if repo.count_accounts() != 0:
            raise RegistrationClosed()
        repo.throttle()

    def _create_registered_account(self, repo, username, display_name, encoded, actor, reason, *, role):
        # Only called after the appropriate authorization in a write transaction.
        if repo.username_exists(username):
            raise DuplicateAdminUsername()
        admin_id = str(uuid4())
        audit = AuditService(repo.conn, self.branch_id, actor)
        with audit.track("admin_users", admin_id, "CREATE", reason):
            account = repo.create_account(admin_id, username, encoded, display_name, is_active=True, role=role if repo.role_schema else None)
        return account

    def register_first_admin(self, username: str, display_name: str, password: str,
                             password_confirmation: str) -> AdminAccount:
        """One-time local GUI bootstrap; no existing row, no automatic login."""
        with self._connection() as repo:
            self._assert_first_registration_open(repo)
        username = normalize_username(username)
        display_name = normalize_display_name(display_name)
        normalized = validate_registration_password(password, password_confirmation)
        # Expensive KDF before acquiring the SQLite write lock.
        encoded = hash_password(normalized)
        with self._connection(write=True) as repo:
            self._assert_first_registration_open(repo)
            account = self._create_registered_account(
                repo, username, display_name, encoded, AuditActor.system(), "최초 관리자 회원가입", role=SUPER_ADMIN)
            # Reset only the valid legacy global throttle when no account existed.
            repo.set_throttle(AuthThrottle())
        self.logout()
        return account

    def register_additional_admin(self, username: str, display_name: str, password: str,
                                  password_confirmation: str, *, expected_session=None) -> AdminAccount:
        """Only a currently authenticated admin can add an account.

        Revalidate the same session and duplicate constraint inside the final
        write transaction after hashing; do not accept a caller-supplied actor.
        """
        original_session = self.require_manager(expected_session=expected_session)  # Reject before validation or hashing.
        username = normalize_username(username)
        display_name = normalize_display_name(display_name)
        normalized = validate_registration_password(password, password_confirmation)
        try:
            with self._connection() as repo:
                if self._session is not original_session:
                    raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
                self._assert_current(repo, expected_session=original_session)
                if repo.username_exists(username):
                    raise DuplicateAdminUsername()
            encoded = hash_password(normalized)
            with self._connection(write=True) as repo:
                if self._session is not original_session:
                    raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
                actor = self._assert_current(repo, expected_session=original_session)
                self._require_manager(original_session)
                account = self._create_registered_account(
                    repo, username, display_name, encoded,
                    AuditActor.admin(actor.account.admin_id), "추가 관리자 계정 등록", role=ADMIN)
            return account
        except (SessionRequired, AuthUnavailable):
            # A failed or uncertain DB/commit invalidates the in-memory session.
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise
        except AuthError:
            raise
        except Exception:
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise AuthUnavailable("관리자 등록 결과를 확인할 수 없습니다. 다시 로그인하세요.") from None

    def list_admin_accounts(self, *, expected_session=None) -> tuple[AdminAccount, ...]:
        """All accounts in this DB, including inactive rows; no password data."""
        original_session = self.require_manager(expected_session=expected_session)
        try:
            with self._connection() as repo:
                self._assert_current(repo, expected_session=original_session)
                accounts = tuple(repo.list_accounts())
            self.require_session(expected_session=original_session)
            return accounts
        except (SessionRequired, AuthUnavailable):
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise
        except Exception:
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise AuthUnavailable("관리자 목록을 조회할 수 없습니다. 다시 로그인하세요.") from None

    def set_admin_active(self, target_admin_id: str, *, is_active: bool,
                         expected_session=None) -> bool:
        """Explicit, idempotent account state change with atomic audit.

        Self-deactivation is allowed only when another usable active account
        remains, and revokes the acting session immediately after commit.
        Authorization, last-account checks and mutation share the write lock.
        """
        original_session = self.require_manager(expected_session=expected_session)
        if type(is_active) is not bool:
            raise AdminAccountError("관리자 상태를 확인하세요.")
        if not isinstance(target_admin_id, str) or not target_admin_id.strip():
            raise AdminAccountNotFound()
        try:
            with self._connection(write=True) as repo:
                self._assert_current(repo, expected_session=original_session)
                target = repo.get_account_by_id(target_admin_id)
                if target is None:
                    raise AdminAccountNotFound()
                if target.role == SUPER_ADMIN:
                    raise SuperAdminProtected()
                if target.is_active == is_active:
                    return False  # no fake audit, no timestamp change
                if is_active:
                    if not self._is_supported_account(repo, target):
                        raise AdminAccountNotUsable()
                elif not any(
                    account.admin_id != target_admin_id and self._is_supported_account(repo, account)
                    for account in repo.list_accounts(active_only=True)
                ):
                    raise LastActiveAdminError()
                audit = AuditService(repo.conn, original_session.branch_id,
                                     AuditActor.admin(original_session.admin_id))
                reason = "관리자 계정 활성화" if is_active else "관리자 계정 비활성화"
                with audit.track("admin_users", target_admin_id, "UPDATE", reason):
                    if not repo.set_account_active(target_admin_id, is_active=is_active):
                        raise AdminAccountConflict()
            if target_admin_id == original_session.admin_id:
                self.logout(expected_session=original_session, reason="ACCOUNT_CHANGED")
            return True
        except (SessionRequired, AuthUnavailable):
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise
        except AuthError:
            raise
        except Exception:
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise AuthUnavailable("관리자 상태 변경 결과를 확인할 수 없습니다. 다시 로그인하세요.") from None

    def delete_admin_account(self, target_admin_id, *, expected_session=None):
        """Soft delete an ordinary account with atomic audit and session revocation."""
        original_session = self.require_manager(expected_session=expected_session)
        if original_session.role != SUPER_ADMIN:
            raise AdminPermissionDenied()
        if not isinstance(target_admin_id, str) or not target_admin_id.strip():
            raise AdminAccountNotFound()
        try:
            with self._connection(write=True) as repo:
                self._assert_current(repo, expected_session=original_session)
                self._require_manager(original_session)
                target = repo.get_account_by_id(target_admin_id)
                if target is None:
                    raise AdminAccountNotFound()
                if target.role == SUPER_ADMIN:
                    raise SuperAdminProtected()
                audit = AuditService(repo.conn, original_session.branch_id,
                                     AuditActor.admin(original_session.admin_id))
                with audit.track("admin_users", target_admin_id, "UPDATE", "관리자 계정 논리적 삭제"):
                    return repo.soft_delete(target_admin_id, deleted_by=original_session.admin_id)
        except (SessionRequired, AuthUnavailable):
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise
        except AuthError:
            raise
        except Exception:
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise AuthUnavailable("관리자 삭제 결과를 확인할 수 없습니다. 다시 로그인하세요.") from None

    def _attempt_state(self, repo):
        state = repo.throttle()
        now = int(self._now())
        if state.locked_until > now:
            raise LoginLocked(state.locked_until - now)
        if state.locked_until:
            state = AuthThrottle()
        return state

    def _audit_attempt(self, repo, action, admin_id, state, *, source="LOGIN"):
        if repo.role_schema:
            auth_audit.record_attempt(repo.conn, self.branch_id, action, admin_id,
                                      state, source=source)

    def _record_failure(self, repo, state, *, message="비밀번호가 올바르지 않습니다.",
                        admin_id=None, source="LOGIN"):
        count = state.failures + 1
        locked = count >= MAX_FAILURES
        new = (AuthThrottle(MAX_FAILURES, int(self._now()) + LOCK_SECONDS)
               if locked else AuthThrottle(count, 0))
        repo.set_throttle(new)
        action = "LOGIN_FAILED" if source == "LOGIN" else "PASSWORD_VERIFY_FAILED"
        self._audit_attempt(repo, action, admin_id, new, source=source)
        if locked:
            self._audit_attempt(repo, "LOGIN_LOCKED", admin_id, new, source=source)
            return LoginLocked(LOCK_SECONDS)
        return InvalidPassword(message)

    def login(self, username=_MISSING, password=_MISSING):
        """Authenticate a named account; retain old v1 fixed-admin compatibility.

        Limiter and auth audit commit together before any success or rejection
        is returned. A failed audit transaction cannot issue a session.
        """
        self.logout(reason="RELOGIN")
        legacy = username is _MISSING or password is _MISSING
        if username is _MISSING and password is _MISSING:
            raise TypeError("login requires credentials")
        if legacy:
            password = username if password is _MISSING else password
            username = ADMIN_USERNAME
        else:
            try:
                username = normalize_username(username)
            except RegistrationInputError:
                username = None
        error = None
        credential = None
        session = None
        with self._connection(write=True) as repo:
            self._require_branch(repo)
            v2 = repo.role_schema
            if legacy and not v2:
                credential = self._legacy_login_credential(repo)
            else:
                if repo.count_accounts() == 0:
                    raise AuthSetupRequired("최초 관리자 계정 설정이 필요합니다.")
                if username is not None:
                    credential = repo.get_credential_by_username(username)
            # A deleted account is not a login credential, but its persisted
            # ID can identify the *target* of a failed attempt for auditing.
            target = (credential.account.admin_id if credential is not None else
                      auth_audit.account_target(repo.conn, username) if v2 else None)
            try:
                state = self._attempt_state(repo)
            except LoginLocked as exc:
                self._audit_attempt(repo, "LOGIN_BLOCKED", target, repo.throttle())
                error = exc
            else:
                if credential is None or not credential.account.is_active:
                    verify_password(password, _DUMMY_HASH)
                    error = self._record_failure(repo, state, message=_INVALID_LOGIN,
                                                 admin_id=target)
                elif verify_password(password, credential.password_hash):
                    repo.set_throttle(AuthThrottle())
                    revision = repo.account_revision(credential.account.admin_id)
                    account = credential.account
                    session = AdminSession(account.admin_id, account.display_name, self.branch_id,
                                           account.username, int(self._now()), account.role,
                                           str(uuid4()) if v2 else None)
                    # Do not audit a successful login if its idle clock cannot
                    # initialize. No session is published before commit.
                    last_activity = self._monotonic_now()
                    if v2:
                        auth_audit.record_login(repo.conn, session)
                else:
                    error = self._record_failure(
                        repo, state, message="비밀번호가 올바르지 않습니다." if legacy and not v2
                        else _INVALID_LOGIN, admin_id=target)
        if error is not None:
            raise error
        # The baseline session is only granted after the successful transaction.
        self._session = session
        self._session_hash = credential.password_hash
        self._session_revision = revision
        self._last_activity = last_activity
        return session

    def _write_session_end(self, session, reason):
        if not auth_audit.record_session_end(self._db, session, reason):
            self.last_logout_audit_failed = True

    def logout(self, *, expected_session=None, reason="MANUAL"):
        """Clear memory first, audit once, never let a stale caller revoke a new login."""
        current = self._session
        if expected_session is not None and current is not expected_session:
            return False
        if reason not in auth_audit.END_REASONS:
            raise ValueError("Invalid session termination reason")
        self._session = None
        self._session_hash = None
        self._session_revision = None
        self._last_activity = None
        if current is not None and current.audit_session_id is not None:
            self.last_logout_audit_failed = False
            if getattr(self._audit_context, "depth", 0):
                pending = getattr(self._audit_context, "pending", None)
                if pending is None:
                    pending = self._audit_context.pending = []
                pending.append((current, reason))
            else:
                self._write_session_end(current, reason)
        return True

    def _monotonic_now(self):
        try:
            value = self._monotonic()
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
                raise ValueError("invalid monotonic clock")
            return value
        except Exception:
            raise AuthUnavailable("관리자 세션 시간을 확인할 수 없습니다. 다시 로그인하세요.") from None

    def _idle_state(self, expected_session=None):
        """Validate identity/deadline locally without extending the idle timer."""
        current = self._local_identity(expected_session)
        try:
            now = self._monotonic_now()
            last = self._last_activity
            if last is None or now < last:
                raise AuthUnavailable("관리자 세션 시간을 확인할 수 없습니다. 다시 로그인하세요.")
            remaining = self._idle_timeout_seconds - (now - last)
            if remaining <= 0:
                raise SessionExpired()
            return current, now, remaining
        except AuthError as exc:
            self.logout(expected_session=current, reason="IDLE_TIMEOUT" if isinstance(exc, SessionExpired) else "AUTH_ERROR")
            raise

    def _local_identity(self, expected_session=None):
        current = self._session
        if current is None:
            raise SessionRequired("관리자 로그인이 필요합니다.")
        # Identity, not equality: logging out and back in as the same admin
        # yields a new session even if all its public fields match.
        if expected_session is not None and current is not expected_session:
            raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        return current

    def _local_session(self, expected_session=None):
        return self._idle_state(expected_session)[0]

    def record_activity(self, *, expected_session=None):
        """Explicit local UI activity only. Polling/DB queries never call this.

        Compare the same monotonic instant to the old deadline before changing
        the activity timestamp; an expired login cannot be revived by input.
        """
        session, now, _ = self._idle_state(expected_session)
        if self._session is not session:
            raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        self._last_activity = now
        return session

    def idle_remaining_ms(self, *, expected_session=None):
        """Remaining non-renewable idle budget for the controller's timer."""
        _, _, remaining = self._idle_state(expected_session)
        return max(1, math.ceil(remaining * 1000))

    def _assert_current(self, repo, *, expected_session=None):
        session = self._local_session(expected_session)
        expected_hash = self._session_hash
        expected_revision = self._session_revision
        admin = repo.get_credential_by_id(session.admin_id)
        revision = repo.account_revision(session.admin_id)
        branch = repo.conn.execute("SELECT 1 FROM branches WHERE branch_id=?", (session.branch_id,)).fetchone()
        if self._session is not session:
            raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        if (admin is None or not admin.account.is_active or branch is None
                or self.branch_id != session.branch_id
                or admin.account.admin_id != session.admin_id
                or admin.account.username != session.username
                or admin.account.display_name != session.display_name
                or admin.account.role != session.role
                or admin.password_hash != expected_hash
                or revision != expected_revision):
            self.logout(expected_session=session, reason="ACCOUNT_CHANGED")
            raise SessionRequired("계정 정보가 변경되었습니다. 다시 로그인하세요.")
        # A DB operation may have waited for a lock until after the deadline.
        self._local_session(session)
        return admin

    def require_session(self, *, expected_session=None):
        """Validate the specific issued in-memory session against the current DB.

        Unauthenticated, stale and expired callers fail before opening a
        database connection. Validation does not extend the idle deadline.
        """
        session = self._local_session(expected_session)
        try:
            with self._connection() as repo:
                self._assert_current(repo, expected_session=session)
            return self._local_session(session)
        except AuthError:
            self.logout(expected_session=session, reason="AUTH_ERROR")
            raise
        except Exception:
            self.logout(expected_session=session, reason="AUTH_ERROR")
            raise AuthUnavailable("관리자 세션을 확인할 수 없습니다. 다시 로그인하세요.") from None

    @contextmanager
    def authorized_connection(self, *, expected_session, write=False):
        """Trusted domain Services only: validate a bound login on the SAME connection.

        For writes the active account, branch and idle deadline are checked
        inside BEGIN IMMEDIATE before and after business/audit mutations.
        No second writer is opened for session-end auditing.
        For reads use a consistent snapshot and revalidate after closing it.
        """
        session = self._local_session(expected_session)
        try:
            with self._connection(write=write) as repo:
                if not write:
                    repo.conn.execute("BEGIN")
                self._assert_current(repo, expected_session=session)
                yield repo.conn, session
                self._assert_current(repo, expected_session=session)
                if not write:
                    repo.conn.rollback()
            if not write:
                self.require_session(expected_session=session)
        except AuthError:
            self.logout(expected_session=session, reason="AUTH_ERROR")
            raise

    def change_password(self, current, new, confirmation=_MISSING, *, expected_session=None):
        """Change only the current admin's credential, with atomic audit.

        The old two-argument service API remains usable by existing trusted
        callers; interactive callers must pass the independently entered confirmation.
        The expensive KDFs run without an open write transaction. Before using
        either result, revalidate the same login, stored credential and limiter
        under BEGIN IMMEDIATE.
        """
        original_session = self.require_session(expected_session=expected_session)
        normalized_new = validate_registration_password(
            new, new if confirmation is _MISSING else confirmation)
        error = None
        try:
            with self._connection(write=original_session.role is not None) as repo:
                admin = self._assert_current(repo, expected_session=original_session)
                try:
                    self._attempt_state(repo)  # Already locked? Do not perform KDFs.
                except LoginLocked as exc:
                    self._audit_attempt(repo, "PASSWORD_VERIFY_BLOCKED", original_session.admin_id,
                                        repo.throttle(), source="PASSWORD_CHANGE")
                    error = exc
                verified_hash = admin.password_hash
            if error is not None:
                raise error

            # This may be expensive. No connection or DB write lock is held.
            verified = verify_password(current, verified_hash)
            same_password = verified and validate_new_password(current) == normalized_new
            encoded = hash_password(normalized_new) if verified and not same_password else None

            with self._connection(write=True) as repo:
                admin = self._assert_current(repo, expected_session=original_session)
                if admin.password_hash != verified_hash:
                    raise SessionRequired("계정 정보가 변경되었습니다. 다시 로그인하세요.")
                # Concurrent login/password attempts may have locked the
                # shared limiter while the verification/derivation ran.
                try:
                    state = self._attempt_state(repo)
                except LoginLocked as exc:
                    self._audit_attempt(repo, "PASSWORD_VERIFY_BLOCKED", original_session.admin_id,
                                        repo.throttle(), source="PASSWORD_CHANGE")
                    error = exc
                if error is not None:
                    pass  # Commit the blocked-attempt audit before raising.
                elif not verified:
                    error = self._record_failure(repo, state, message="현재 비밀번호가 올바르지 않습니다.",
                                                 admin_id=original_session.admin_id, source="PASSWORD_CHANGE")
                elif same_password:
                    repo.set_throttle(AuthThrottle())
                    error = PasswordPolicyError("현재 비밀번호와 다른 비밀번호를 사용하세요.")
                else:
                    admin_id = original_session.admin_id
                    audit = AuditService(repo.conn, original_session.branch_id, AuditActor.admin(admin_id))
                    with audit.track("admin_users", admin_id, "UPDATE", "관리자 비밀번호 변경"):
                        repo.replace_password_hash(admin_id, verified_hash, encoded)
                    repo.set_throttle(AuthThrottle())
        except AdminAccountConflict:
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise AuthUnavailable("계정 상태가 변경되었습니다. 다시 로그인하세요.") from None
        except (SessionRequired, AuthUnavailable):
            # Credential/DB errors, including uncertain commit, invalidate
            # only the affected login (never a subsequent login).
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise
        except AuthError:
            raise  # Expected policy/limiter rejection.
        except Exception:
            self.logout(expected_session=original_session, reason="AUTH_ERROR")
            raise AuthUnavailable("비밀번호 변경 결과를 확인할 수 없습니다. 다시 로그인하세요.") from None
        # Wrong-password attempts must commit the updated limiter, not roll it
        # back when raising the user-facing validation error.
        if error is not None:
            raise error
        self.logout(expected_session=original_session, reason="PASSWORD_CHANGED")
