"""Persistent device clock hold in existing app_settings; caller owns transaction."""
import json


class ClockStateRepository:
    def __init__(self, conn, device_id: str):
        self.conn = conn
        self.key = f"clock_hold:{device_id}"

    def get_hold(self) -> str | None:
        row = self.conn.execute(
            "SELECT value_json FROM app_settings WHERE setting_key=?", (self.key,)
        ).fetchone()
        if row is None:
            return None
        reason = json.loads(row[0])
        if not isinstance(reason, str) or not reason:
            raise RuntimeError("Invalid clock hold state")
        return reason

    def hold(self, reason: str) -> None:
        self.conn.execute("""
            INSERT INTO app_settings(setting_key,value_json,note)
            VALUES (?,?,'STEP 11: device clock quarantine')
            ON CONFLICT(setting_key) DO NOTHING
        """, (self.key, json.dumps(reason)))

    def clear(self) -> None:
        self.conn.execute("DELETE FROM app_settings WHERE setting_key=?", (self.key,))
