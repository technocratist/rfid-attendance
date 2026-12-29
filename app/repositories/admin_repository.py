"""Administrator persistence on existing schema v1.

New account mutations join a caller-owned transaction. Service owns authorization,
bootstrap rules, auditing, password hashing and commit/rollback. Legacy singleton
methods/throttle remain for the current authentication flow until later steps.
"""
import json
import sqlite3

from app.infrastructure.password_hasher import check_hash_format
from app.database.schema_versions import schema_version, ROLE_SCHEMA_VERSIONS
from app.models.auth import (
    ADMIN_USERNAME, MAX_FAILURES, AdminAccount, AdminAccountCredential,
    AdminCredential, AuthThrottle, AuthUnavailable, DuplicateAdminUsername,
    AdminAccountNotFound, AdminAccountConflict, LastActiveAdminError, SUPER_ADMIN, ADMIN, SuperAdminProtected,
)

THROTTLE_KEY = "auth:admin:throttle"
_ACCOUNT_COLUMNS = "admin_id,username,display_name,is_active,created_at,updated_at"


def _account(row):
    if row is None:
        return None
    return AdminAccount(row["admin_id"], row["username"], row["display_name"],
                        bool(row["is_active"]), row["created_at"], row["updated_at"],
                        row["role"] if "role" in row.keys() else None,
                        row["deleted_at"] if "deleted_at" in row.keys() else None,
                        row["deleted_by"] if "deleted_by" in row.keys() else None)


def _credential(row):
    if row is None:
        return None
    return AdminAccountCredential(_account(row), row["password_hash"])


def _required_text(value):
    # Only persistence-level safety checks; username/display name policies
    # and canonicalization belong to STEP 18.2. Retain exact stored spelling.
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("유효한 관리자 계정 정보가 필요합니다.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("유효한 관리자 계정 정보가 필요합니다.") from None
    return value


def _flag(value):
    if type(value) is not bool:
        raise ValueError("계정 상태는 bool 값이어야 합니다.")
    return int(value)


class AdminRepository:
    def __init__(self, conn):
        self.conn = conn

    @property
    def role_schema(self):
        return schema_version(self.conn) in ROLE_SCHEMA_VERSIONS

    @property
    def _columns(self):
        return _ACCOUNT_COLUMNS + (",role,deleted_at,deleted_by" if self.role_schema else "")

    @property
    def _visible(self):
        return " AND deleted_at IS NULL" if self.role_schema else ""

    # ---- STEP 18.1: multi-account persistence ----

    def _require_transaction(self):
        if not self.conn.in_transaction:
            raise RuntimeError("Admin account mutations require a caller-owned transaction")

    def get_account_by_id(self, admin_id: str) -> AdminAccount | None:
        row = self.conn.execute(
            f"SELECT {self._columns} FROM admin_users WHERE admin_id=?{self._visible}", (admin_id,)
        ).fetchone()
        return _account(row)

    def get_account_by_username(self, username: str) -> AdminAccount | None:
        row = self.conn.execute(
            f"SELECT {self._columns} FROM admin_users WHERE username=? COLLATE NOCASE{self._visible}",
            (_required_text(username),),
        ).fetchone()
        return _account(row)

    def get_credential_by_id(self, admin_id: str) -> AdminAccountCredential | None:
        row = self.conn.execute(
            f"SELECT {self._columns},password_hash FROM admin_users WHERE admin_id=?{self._visible}",
            (admin_id,),
        ).fetchone()
        return _credential(row)

    def get_credential_by_username(self, username: str) -> AdminAccountCredential | None:
        # Inactive accounts are returned so authentication can reject explicitly.
        row = self.conn.execute(
            f"SELECT {self._columns},password_hash FROM admin_users WHERE username=? COLLATE NOCASE{self._visible}",
            (_required_text(username),),
        ).fetchone()
        return _credential(row)

    def list_accounts(self, *, active_only: bool = False) -> list[AdminAccount]:
        rows = self.conn.execute(
            f"""SELECT {self._columns} FROM admin_users
                WHERE (?=0 OR is_active=1){self._visible}
                ORDER BY username COLLATE NOCASE, admin_id""",
            (_flag(active_only),),
        ).fetchall()
        return [_account(row) for row in rows]

    def account_revision(self, admin_id: str) -> int:
        """Monotonic revision of audited account changes, independent of wall clock.

        audit_logs is append-only in schema v1. Even two status changes in
        the same second invalidate the older login, without a schema change.
        """
        return self.conn.execute(
            """SELECT count(*) FROM audit_logs
               WHERE target_table='admin_users' AND target_id=? AND action='UPDATE'""",
            (admin_id,),
        ).fetchone()[0]

    def username_exists(self, username: str) -> bool:
        # Match the existing UNIQUE COLLATE NOCASE constraint, including
        # inactive accounts; this precheck is not the concurrency guarantee.
        return self.conn.execute(
            "SELECT 1 FROM admin_users WHERE username=? COLLATE NOCASE", (_required_text(username),)
        ).fetchone() is not None

    def count_accounts(self, *, active_only: bool = False) -> int:
        return self.conn.execute(
            "SELECT count(*) FROM admin_users WHERE (?=0 OR is_active=1)",
            (_flag(active_only),),
        ).fetchone()[0]

    def create_account(self, admin_id: str, username: str, password_hash: str,
                       display_name: str, *, is_active: bool = True, role=None) -> AdminAccount:
        """Insert an encoded credential; no upsert/overwrite or implicit commit."""
        self._require_transaction()
        values = (_required_text(admin_id), _required_text(username),
                  password_hash, _required_text(display_name), _flag(is_active))
        check_hash_format(password_hash)  # Existing format parser; no KDF here.
        try:
            if self.role_schema:
                if role not in (SUPER_ADMIN, ADMIN):
                    raise ValueError("Administrator role required")
                if self.username_exists(username):
                    raise DuplicateAdminUsername()
                cursor = self.conn.execute("""
                    INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active,role)
                    VALUES(?,?,?,?,?,?)
                    ON CONFLICT(username) DO NOTHING
                """, (*values, role))
            else:
                cursor = self.conn.execute("""
                    INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active)
                    VALUES(?,?,?,?,?)
                    ON CONFLICT(username) DO NOTHING
                """, values)
        except sqlite3.IntegrityError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise AdminAccountConflict() from None
            raise
        if cursor.rowcount != 1:
            raise DuplicateAdminUsername()
        return self.get_account_by_id(admin_id)

    def update_display_name(self, admin_id: str, display_name: str) -> bool:
        """Update mutable profile data. IDs/usernames remain stable in this step."""
        self._require_transaction()
        name = _required_text(display_name)
        cursor = self.conn.execute("""
            UPDATE admin_users SET display_name=?, updated_at=unixepoch()
            WHERE admin_id=? AND display_name<>?
        """, (name, admin_id, name))
        if cursor.rowcount == 1:
            return True
        if self.get_account_by_id(admin_id) is None:
            raise AdminAccountNotFound()
        return False  # Already identical; don't fabricate a change.

    def set_account_active(self, admin_id: str, *, is_active: bool) -> bool:
        """Change state without deleting history or disabling the last active admin.

        The last-active guard is in the same UPDATE statement (not a racy
        precheck). The caller should use BEGIN IMMEDIATE for its transaction.
        """
        self._require_transaction()
        active = _flag(is_active)
        if self.role_schema:
            account = self.get_account_by_id(admin_id)
            if account is None:
                raise AdminAccountNotFound()
            if account.role == SUPER_ADMIN:
                raise SuperAdminProtected()
        if is_active:
            # Legacy/hardware fixtures may have inactive, unsupported hashes.
            # Do not promote such a row into an apparently usable account.
            credential = self.get_credential_by_id(admin_id)
            if credential is None:
                raise AdminAccountNotFound()
            if not credential.account.is_active:
                check_hash_format(credential.password_hash)
        cursor = self.conn.execute(f"""
            UPDATE admin_users SET is_active=?, updated_at=unixepoch()
            WHERE admin_id=? AND is_active<>?{self._visible}
              AND (?=1 OR EXISTS (
                    SELECT 1 FROM admin_users AS other
                    WHERE other.is_active=1 AND other.admin_id<>?
              ))
        """, (active, admin_id, active, active, admin_id))
        if cursor.rowcount == 1:
            return True
        account = self.get_account_by_id(admin_id)
        if account is None:
            raise AdminAccountNotFound()
        if account.is_active == is_active:
            return False
        # A still-active target blocked by the atomic EXISTS condition.
        raise LastActiveAdminError()

    def soft_delete(self, admin_id: str, *, deleted_by: str) -> bool:
        self._require_transaction()
        if not self.role_schema:
            raise AuthUnavailable("관리자 권한 DB 마이그레이션이 필요합니다.")
        account = self.get_account_by_id(admin_id)
        if account is None:
            raise AdminAccountNotFound()
        if account.role == SUPER_ADMIN:
            raise SuperAdminProtected()
        cursor = self.conn.execute("""
            UPDATE admin_users SET is_active=0,deleted_at=unixepoch(),deleted_by=?,updated_at=unixepoch()
            WHERE admin_id=? AND role='ADMIN' AND deleted_at IS NULL
        """, (deleted_by, admin_id))
        if cursor.rowcount != 1:
            raise AdminAccountConflict()
        return True

    def replace_password_hash(self, admin_id: str, expected_hash: str, new_hash: str) -> None:
        """Compare-and-swap for an active account; only pre-encoded hashes."""
        self._require_transaction()
        check_hash_format(expected_hash)
        check_hash_format(new_hash)
        if expected_hash == new_hash:
            raise AdminAccountConflict()
        cursor = self.conn.execute("""
            UPDATE admin_users SET password_hash=?, updated_at=unixepoch()
            WHERE admin_id=? AND is_active=1 AND password_hash=?
        """, (new_hash, admin_id, expected_hash))
        if cursor.rowcount != 1:
            raise AdminAccountConflict()

    # ---- Compatibility: existing singleton auth and throttle ----

    def branch_id(self, code=None):
        if code is not None:
            row = self.conn.execute("SELECT branch_id FROM branches WHERE branch_code=?", (code,)).fetchone()
            if row is None:
                raise AuthUnavailable("지점 코드를 확인하세요.")
            return row[0]
        rows = self.conn.execute("SELECT branch_id FROM branches ORDER BY branch_id LIMIT 2").fetchall()
        if len(rows) != 1:
            raise AuthUnavailable("지점이 한 개일 때만 자동 선택됩니다. 지점을 등록하거나 --branch-code를 지정하세요.")
        return rows[0][0]

    def get_admin(self):
        row = self.conn.execute("""
            SELECT admin_id,password_hash,display_name,is_active FROM admin_users WHERE username=?
        """, (ADMIN_USERNAME,)).fetchone()
        if row is None:
            return None
        return AdminCredential(row["admin_id"], row["password_hash"], row["display_name"], bool(row["is_active"]))

    def other_active_exists(self):
        return self.conn.execute("SELECT 1 FROM admin_users WHERE is_active=1 AND username<>? LIMIT 1",
                                 (ADMIN_USERNAME,)).fetchone() is not None

    def insert_admin(self, admin_id, encoded):
        self.create_account(admin_id, ADMIN_USERNAME, encoded, "관리자",
                            role=SUPER_ADMIN if self.role_schema else None)

    def update_password(self, admin_id, expected_hash, new_hash):
        self._require_transaction()
        check_hash_format(new_hash)
        cursor = self.conn.execute("""
            UPDATE admin_users SET password_hash=?,updated_at=unixepoch()
            WHERE admin_id=? AND username=? AND is_active=1 AND password_hash=?
        """, (new_hash, admin_id, ADMIN_USERNAME, expected_hash))
        if cursor.rowcount != 1:
            raise AuthUnavailable("계정 상태가 변경되었습니다. 다시 로그인하세요.")

    def throttle(self):
        row = self.conn.execute("SELECT value_json FROM app_settings WHERE setting_key=?",
                                (THROTTLE_KEY,)).fetchone()
        if row is None:
            return AuthThrottle()
        try:
            data = json.loads(row[0])
            if not isinstance(data, dict) or set(data) != {"failures", "locked_until"}:
                raise ValueError
            failures, locked_until = data["failures"], data["locked_until"]
            if type(failures) is not int or type(locked_until) is not int:
                raise ValueError
            if not 0 <= failures <= MAX_FAILURES or not 0 <= locked_until <= 2**63-1:
                raise ValueError
            if (failures == MAX_FAILURES) != (locked_until > 0):
                raise ValueError
            return AuthThrottle(failures, locked_until)
        except (ValueError, TypeError):
            raise AuthUnavailable("인증 제한 상태가 비정상입니다. 운영자 확인이 필요합니다.") from None

    def set_throttle(self, value):
        if value.failures == 0 and value.locked_until == 0:
            self.conn.execute("DELETE FROM app_settings WHERE setting_key=?", (THROTTLE_KEY,))
            return
        raw = json.dumps({"failures": value.failures, "locked_until": value.locked_until})
        self.conn.execute("""
            INSERT INTO app_settings(setting_key,value_json,note)
            VALUES(?,?,'STEP 18: persistent admin login throttle')
            ON CONFLICT(setting_key) DO UPDATE SET value_json=excluded.value_json,updated_at=unixepoch()
        """, (THROTTLE_KEY, raw))
