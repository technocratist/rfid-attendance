"""STEP 20.15: v8 card register/assign under repeated transient entry BUSY."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from app.database.connection import get_connection
from app.models.rfid_card import RfidCardInput, DuplicateCardUID, CardAssignmentError
from app.services import auth_service
from app.services.admin_session_access import AdminSessionAccess
from app.services.rfid_card_service import RfidCardService
from test_admin_login import PASSWORD


class CardWriteContentionTests(unittest.TestCase):
    def test_concurrent_card_write_recovers_and_preserves_uniqueness(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / "v8.db"
        schema = Path(__file__).resolve().parents[1] / "app/database/schema_v8.sql"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
            conn.execute("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on)
                            VALUES('e','b','001','Employee','2020-01-01')""")
            conn.commit()
        auth = auth_service.AuthService(db, "BR", require_role_schema=True)
        auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)
        services = []
        for _ in range(2):
            other = auth_service.AuthService(db, "BR", require_role_schema=True)
            services.append(RfidCardService(AdminSessionAccess(other, other.login("owner", PASSWORD))))

        def race(values, operation, expected_error):
            barrier = threading.Barrier(2)
            state = threading.local()
            def connect(*args, **kwargs):
                if not kwargs["read_only"] and getattr(state, "remaining", 0):
                    state.remaining -= 1
                    exc = sqlite3.OperationalError("injected entry contention")
                    exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
                    raise exc
                return get_connection(*args, **kwargs)
            def worker(pair):
                state.remaining = 4
                barrier.wait(timeout=15)
                try:
                    return operation(*pair)
                except expected_error:
                    return None
                finally:
                    self.assertEqual(state.remaining, 0)
            with patch.object(auth_service, "get_connection", side_effect=connect):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(worker, zip(services, values)))
            self.assertEqual(sum(result is not None for result in results), 1)
            return next(result for result in results if result is not None)

        first = race((RfidCardInput(" ABC ", "001"), RfidCardInput("abc", "002")),
                     lambda service, data: service.register(data), DuplicateCardUID)
        second = services[0].register(RfidCardInput("DEF", "003"))
        race((first.card_id, second.card_id),
             lambda service, card_id: service.assign(card_id, "e"), CardAssignmentError)
        with closing(get_connection(db, read_only=True)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM rfid_cards").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM card_assignments WHERE returned_at IS NULL").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)


if __name__ == "__main__":
    unittest.main()
