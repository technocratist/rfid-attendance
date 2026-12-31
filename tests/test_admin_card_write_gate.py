"""Repeat unmocked v8 UID/employee contention using real STEP20.15 services."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from app.database.connection import get_connection
from app.models.rfid_card import RfidCardInput, DuplicateCardUID, CardAssignmentError
from app.services.auth_service import AuthService
from app.services.admin_session_access import AdminSessionAccess
from app.services.rfid_card_service import RfidCardService
from test_admin_login import PASSWORD


class RealCardWriteGateTests(unittest.TestCase):
    def test_repeated_concurrent_registration_and_assignment(self):
        temp = tempfile.TemporaryDirectory(prefix="rfid-write-gate-")
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / "v8.db"
        schema = Path(__file__).resolve().parents[1] / "app/database/schema_v8.sql"
        rounds = 10
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
            conn.executemany("""INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on)
                              VALUES(?,'b',?,'Employee','2020-01-01')""",
                             [(f"e{i}", f"E{i}") for i in range(rounds)])
            conn.commit()
        auth = AuthService(db, "BR", require_role_schema=True)
        auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)
        services = []
        for _ in range(2):
            other = AuthService(db, "BR", require_role_schema=True)
            services.append(RfidCardService(AdminSessionAccess(other, other.login("owner", PASSWORD))))

        def race(values, operation, expected_error):
            barrier = threading.Barrier(2)
            def worker(pair):
                service, value = pair
                barrier.wait(timeout=15)
                try:
                    return operation(service, value)
                except expected_error:
                    return None
            # Collect BOTH worker outcomes, so a competing worker failure
            # cannot be hidden by pool.map's first exception.
            results, errors = [], []
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(worker, pair) for pair in zip(services, values)]
                for i, future in enumerate(futures):
                    try:
                        results.append(future.result(timeout=20))
                    except Exception as exc:
                        exc.add_note(f"worker_index={i}")
                        errors.append(exc)
            if errors:
                raise ExceptionGroup("Concurrent card operation failed", errors)
            self.assertEqual(sum(entry is not None for entry in results), 1)
            return next(entry for entry in results if entry is not None)

        for i in range(rounds):
            with self.subTest(round=i):
                first = race((RfidCardInput(f" ABC{i:X} ", f"A{i}"),
                              RfidCardInput(f"abc{i:x}", f"B{i}")),
                             lambda svc, data: svc.register(data), DuplicateCardUID)
                second = services[0].register(RfidCardInput(f"DEF{i:X}", f"C{i}"))
                race((first.card_id, second.card_id),
                     lambda svc, card_id: svc.assign(card_id, f"e{i}"), CardAssignmentError)
        with closing(get_connection(db, read_only=True)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM rfid_cards").fetchone()[0], rounds * 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM card_assignments WHERE returned_at IS NULL").fetchone()[0], rounds)
            self.assertEqual(conn.execute("SELECT count(*) FROM audit_logs WHERE target_table='rfid_cards' AND action='CREATE'").fetchone()[0], rounds * 2)
            self.assertEqual(conn.execute("SELECT count(*) FROM audit_logs WHERE target_table='card_assignments' AND action='ASSIGN'").fetchone()[0], rounds)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)


if __name__ == "__main__":
    unittest.main()
