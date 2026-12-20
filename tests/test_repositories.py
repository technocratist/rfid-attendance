"""STEP 05 Repository 자동화 테스트 (운영 DB 대신 임시 DB 사용).

실행: python -m unittest discover -s tests -p test_repositories.py -v
pytest도 unittest 기반 테스트를 실행할 수 있다.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.database.connection import BASE_DIR, get_connection
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.card_repository import CardRepository
from app.repositories.employee_repository import EmployeeRepository


def find_schema() -> Path:
    candidates = [
        BASE_DIR / "app" / "database" / "schema_v1.sql",
        BASE_DIR / "app" / "database" / "RFID_SQLite_schema_v1.0.sql",
        BASE_DIR / "deliverables" / "RFID_SQLite_schema_v1.0.sql",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "Schema v1.0 SQL을 app/database/schema_v1.sql에 배치하세요."
    )


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        # 모든 테스트는 매번 새 임시 DB에서 실행한다.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "test.db"

        with closing(sqlite3.connect(self.db_path)) as setup:
            setup.executescript(find_schema().read_text(encoding="utf-8-sig"))
            with setup:
                setup.executemany(
                    "INSERT INTO branches(branch_id, branch_code, name) VALUES (?, ?, ?)",
                    [("A", "BR-A", "테스트 A"), ("B", "BR-B", "테스트 B")],
                )
                setup.execute(
                    """
                    INSERT INTO admin_users(
                        admin_id, username, password_hash, display_name, is_active
                    ) VALUES ('ADMIN', 'test_only', '!DISABLED', '테스트', 0)
                    """
                )
                setup.executemany(
                    """
                    INSERT INTO employees(
                        employee_id, branch_id, employee_code, name, hired_on
                    ) VALUES (?, ?, ?, ?, '2026-01-01')
                    """,
                    [
                        ("E-A", "A", "EMP-001", "테스트 직원 A"),
                        ("E-B", "B", "EMP-001", "테스트 직원 B"),
                        ("E-INACTIVE", "A", "EMP-002", "비활성 직원"),
                    ],
                )
                setup.executemany(
                    """
                    INSERT INTO rfid_cards(
                        card_id, branch_id, uid, card_number, status
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        ("C-A", "A", "0001234567", "001", "ENABLED"),
                        ("C-B", "B", "0001234567", "001", "ENABLED"),
                        ("C-LOST", "A", "0001234568", "001", "LOST"),
                        ("C-FREE", "A", "0001234569", "002", "ENABLED"),
                        ("C-RETURN", "A", "0001234570", "003", "ENABLED"),
                        ("C-INACTIVE", "A", "0001234571", "004", "ENABLED"),
                        ("C-DISABLED", "A", "0001234572", "005", "DISABLED"),
                    ],
                )
                setup.executemany(
                    """
                    INSERT INTO card_assignments(
                        assignment_id, branch_id, card_id, employee_id,
                        assigned_at, assigned_by
                    ) VALUES (?, ?, ?, ?, ?, 'ADMIN')
                    """,
                    [
                        ("OLD", "A", "C-RETURN", "E-A", 100),
                    ],
                )
                setup.execute(
                    """
                    UPDATE card_assignments
                    SET returned_at=200, returned_by='ADMIN', return_reason='테스트 회수'
                    WHERE assignment_id='OLD'
                    """
                )
                setup.executemany(
                    """
                    INSERT INTO card_assignments(
                        assignment_id, branch_id, card_id, employee_id,
                        assigned_at, assigned_by
                    ) VALUES (?, ?, ?, ?, ?, 'ADMIN')
                    """,
                    [
                        ("ACTIVE-A", "A", "C-A", "E-A", 200),
                        ("ACTIVE-B", "B", "C-B", "E-B", 200),
                        ("ACTIVE-I", "A", "C-INACTIVE", "E-INACTIVE", 200),
                    ],
                )
                setup.execute(
                    "UPDATE employees SET status='INACTIVE' WHERE employee_id='E-INACTIVE'"
                )

        self.conn = get_connection(self.db_path, read_only=True)
        self.addCleanup(self.conn.close)
        self.cards = CardRepository(self.conn)
        self.employees = EmployeeRepository(self.conn)
        self.assignments = AssignmentRepository(self.conn)

    def test_registered_uid_to_employee(self):
        card = self.cards.get_card_by_uid("A", "0001234567")
        assignment = self.assignments.get_active_assignment("A", card["card_id"])
        employee = self.employees.get_employee("A", assignment["employee_id"])
        self.assertEqual(employee["name"], "테스트 직원 A")
        self.assertEqual(employee["status"], "ACTIVE")

    def test_leading_zero_preserved(self):
        self.assertIsNotNone(self.cards.get_card_by_uid("A", "0001234567"))
        self.assertIsNone(self.cards.get_card_by_uid("A", "1234567"))

    def test_unregistered_uid(self):
        self.assertIsNone(self.cards.get_card_by_uid("A", "9999999999"))

    def test_same_uid_different_branch(self):
        self.assertEqual(
            self.cards.get_card_by_uid("B", "0001234567")["card_id"], "C-B"
        )
        self.assertEqual(
            self.employees.get_employee_by_code("B", "EMP-001")["employee_id"], "E-B"
        )

    def test_wrong_branch(self):
        self.assertIsNone(self.cards.get_card_by_id("B", "C-A"))
        self.assertIsNone(self.employees.get_employee("B", "E-A"))
        self.assertIsNone(self.assignments.get_active_assignment("B", "C-A"))

    def test_lost_and_disabled_cards_are_returned(self):
        self.assertEqual(
            self.cards.get_card_by_uid("A", "0001234568")["status"], "LOST"
        )
        self.assertEqual(
            self.cards.get_card_by_uid("A", "0001234572")["status"], "DISABLED"
        )

    def test_reused_card_number(self):
        cards = self.cards.get_cards_by_number("A", "001")
        self.assertEqual({row["card_id"] for row in cards}, {"C-A", "C-LOST"})

    def test_unassigned_card(self):
        self.assertIsNone(self.assignments.get_active_assignment("A", "C-FREE"))

    def test_returned_assignment_excluded(self):
        self.assertIsNone(self.assignments.get_active_assignment("A", "C-RETURN"))
        self.assertEqual(
            self.assignments.get_active_assignment_by_employee("A", "E-A")["card_id"],
            "C-A",
        )

    def test_inactive_employee_is_returned(self):
        employee = self.employees.get_employee("A", "E-INACTIVE")
        self.assertEqual(employee["status"], "INACTIVE")

    def test_parameter_binding(self):
        self.assertIsNone(self.cards.get_card_by_uid("A", "' OR 1=1 --"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM rfid_cards").fetchone()[0], 7)

    def test_read_only_and_foreign_keys(self):
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("UPDATE employees SET name='변경'")

    def test_missing_db_not_created(self):
        missing = self.db_path.parent / "missing.db"
        with self.assertRaises(FileNotFoundError):
            get_connection(missing)
        self.assertFalse(missing.exists())

    def test_explicit_transaction_rollback(self):
        # STEP 07에서 사용하게 될 명시적 트랜잭션 방식 검증
        with closing(get_connection(self.db_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE employees SET name='변경' WHERE employee_id='E-A'")
            conn.rollback()
            self.assertEqual(
                conn.execute("SELECT name FROM employees WHERE employee_id='E-A'").fetchone()[0],
                "테스트 직원 A",
            )


if __name__ == "__main__":
    unittest.main()
