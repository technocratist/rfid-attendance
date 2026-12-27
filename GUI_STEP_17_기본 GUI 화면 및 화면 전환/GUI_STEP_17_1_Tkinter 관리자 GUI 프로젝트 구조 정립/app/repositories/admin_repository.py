"""Fixed admin identity and DB-wide persistent login throttling."""
import json

from app.models.auth import (ADMIN_USERNAME, MAX_FAILURES, AdminCredential, AuthThrottle,
                             AuthUnavailable)

THROTTLE_KEY = "auth:admin:throttle"


class AdminRepository:
    def __init__(self, conn):
        self.conn = conn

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
        self.conn.execute("""
            INSERT INTO admin_users(admin_id,username,password_hash,display_name,is_active)
            VALUES(?,?,?,?,1)
        """, (admin_id, ADMIN_USERNAME, encoded, "관리자"))

    def update_password(self, admin_id, expected_hash, new_hash):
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
