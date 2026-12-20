"""직원 조회 Repository."""

import sqlite3


class EmployeeRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get_employee(
        self, branch_id: str, employee_id: str
    ) -> sqlite3.Row | None:
        """지점과 고유 직원 ID를 기준으로 직원 1명을 조회한다."""

        # 비활성/퇴사 직원의 상태도 판단할 수 있도록
        # ACTIVE 상태만으로 필터링하지 않는다.
        cursor = self.conn.execute(
            """
            SELECT employee_id, branch_id, employee_code, name, phone,
                   hired_on, resigned_on, status, created_at, updated_at
            FROM employees
            WHERE branch_id = ? AND employee_id = ?
            """,
            (branch_id, employee_id),
        )
        return cursor.fetchone()

    def get_employee_by_code(
        self, branch_id: str, employee_code: str
    ) -> sqlite3.Row | None:
        """지점별 직원 관리번호로 조회한다."""
        cursor = self.conn.execute(
            """
            SELECT employee_id, branch_id, employee_code, name, phone,
                   hired_on, resigned_on, status, created_at, updated_at
            FROM employees
            WHERE branch_id = ? AND employee_code = ?
            """,
            (branch_id, employee_code),
        )
        return cursor.fetchone()
