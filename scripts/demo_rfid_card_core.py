"""Safe STEP 20.1/2 demonstration. Creates and deletes its own temporary DB.

Run: python -m scripts.demo_rfid_card_core
No DB path argument, production DB access, GUI, or real RFID hardware.
"""
from contextlib import closing
from pathlib import Path
import secrets
import sqlite3
import tempfile

from app.database.connection import get_connection
from app.infrastructure.system_clock import today_kst
from app.models.employee import EmployeeInput
from app.models.rfid_card import RfidCardInput
from app.services.admin_session_access import AdminSessionAccess
from app.services.auth_service import AuthService
from app.services.employee_service import EmployeeService
from app.services.rfid_card_service import RfidCardService

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="rfid-step20-demo-") as folder:
        db = Path(folder) / "demo.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript((ROOT / "app/database/schema_v7.sql").read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('demo','DEMO','Temporary demo')")
            conn.commit()
        auth = AuthService(db,"DEMO",require_role_schema=True)
        password = secrets.token_urlsafe(24)
        auth.register_first_admin("demo-admin","Demo Admin",password,password)
        access = AdminSessionAccess(auth,auth.login("demo-admin",password))
        try:
            staff = EmployeeService(access)
            service = RfidCardService(access)
            hired = today_kst().isoformat()
            a = staff.register(EmployeeInput("001","Demo A",hired,position="계약직",workplace_code="SS_GN1"))
            b = staff.register(EmployeeInput("002","Demo B",hired,position="계약직",workplace_code="SS_GN1"))
            card = service.register(RfidCardInput("0009062148","001"))
            print(f"REGISTER: {card.card_number} UID={card.uid} status={card.status}")
            first = service.assign(card.card_id,a.employee_id)
            print(f"ASSIGN: {a.employee_code} / {first.assignment_id}")
            updated = service.update(card.card_id,card_number="009",expected=card)
            print(f"UPDATE: {updated.card_number}")
            second = service.reassign(card.card_id,b.employee_id,expected_assignment_id=first.assignment_id,reason="Demo transfer")
            print(f"REASSIGN: {b.employee_code} / {second.assignment_id}")
            service.revoke(card.card_id,expected_assignment_id=second.assignment_id,reason="Demo return")
            print("REVOKE: no active assignment:",service.current_assignment(card.card_id) is None)
            registered = service.search()
            history = service.history(card_id=card.card_id)
            print(f"REGISTRY: {registered.total} card(s) / {registered.items[0].display_status}")
            print(f"HISTORY: {history.total} assignment(s)")
            assert registered.total == 1 and history.total == 2
            assert all(row.returned_at is not None for row in history.items)
            with closing(get_connection(db,read_only=True)) as conn:
                assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
                assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            auth.logout()
    print("DEMO_OK: temporary test DB removed; existing project DB files were not used.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
