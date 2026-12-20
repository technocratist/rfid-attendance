"""Read positive integer attendance settings; fail closed on invalid configuration."""
import json

class SettingsRepository:
    def __init__(self, conn):
        self.conn = conn

    def positive_int(self, key):
        row = self.conn.execute('SELECT value_json FROM app_settings WHERE setting_key=?', (key,)).fetchone()
        value = json.loads(row[0]) if row else None
        if type(value) is not int or value <= 0:
            raise RuntimeError(f'Invalid setting: {key}')
        return value
