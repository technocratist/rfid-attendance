"""RFID 카드 지급 관계 조회 Repository."""

import sqlite3


class AssignmentRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get_active_assignment(
        self, branch_id: str, card_id: str
    ) -> sqlite3.Row | None:
        """종료되지 않은 카드 지급 이력을 조회한다."""

        # returned_at IS NULL: 지급 관계가 종료되지 않음.
        # 기존 부분 고유 인덱스에 의해 해당 카드의 활성 지급은 최대 1건.
        # assigned_at이 태그 시각보다 뒤인지 등은 Service에서 판정한다.
        cursor = self.conn.execute(
            """
            SELECT assignment_id, branch_id, card_id, employee_id,
                   assigned_at, returned_at, assigned_by,
                   returned_by, return_reason
            FROM card_assignments
            WHERE branch_id = ?
              AND card_id = ?
              AND returned_at IS NULL
            """,
            (branch_id, card_id),
        )
        return cursor.fetchone()

    def get_active_assignment_by_employee(
        self, branch_id: str, employee_id: str
    ) -> sqlite3.Row | None:
        """직원에게 현재 지급 관계가 열려 있는 카드 조회."""
        cursor = self.conn.execute(
            """
            SELECT assignment_id, branch_id, card_id, employee_id,
                   assigned_at, returned_at, assigned_by,
                   returned_by, return_reason
            FROM card_assignments
            WHERE branch_id = ?
              AND employee_id = ?
              AND returned_at IS NULL
            """,
            (branch_id, employee_id),
        )
        return cursor.fetchone()
