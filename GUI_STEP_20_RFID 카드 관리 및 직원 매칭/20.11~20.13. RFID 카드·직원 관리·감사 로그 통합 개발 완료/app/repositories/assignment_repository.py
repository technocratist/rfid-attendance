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


# Legacy AttendanceService methods continue to return sqlite3.Row as before.
from app.models.rfid_card import (CardAssignment, CardAssignmentPage, RfidCardConflict,
                                  AssignmentEmployee, AssignmentEmployeePage)


class CardAssignmentRepository(AssignmentRepository):
    """Historical assignments are append-only except one controlled return."""

    @staticmethod
    def _record(row):
        return None if row is None else CardAssignment(**dict(row))

    def get(self, branch_id, assignment_id):
        return self._record(self.conn.execute("""SELECT assignment_id,branch_id,card_id,employee_id,
            assigned_at,returned_at,assigned_by,returned_by,return_reason FROM card_assignments
            WHERE branch_id=? AND assignment_id=?""", (branch_id,assignment_id)).fetchone())

    def current_for_card(self, branch_id, card_id):
        return self._record(self.get_active_assignment(branch_id,card_id))

    def current_for_employee(self, branch_id, employee_id):
        return self._record(self.get_active_assignment_by_employee(branch_id,employee_id))

    def history(self, branch_id, *, card_id=None, employee_id=None, limit=100, offset=0):
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 2**31-1:
            raise ValueError("Invalid pagination")
        if card_id is None and employee_id is None:
            raise ValueError("History requires a card or employee")
        where = " WHERE branch_id=?"
        params = [branch_id]
        for column,value in (("card_id",card_id),("employee_id",employee_id)):
            if value is not None:
                where += " AND " + column + "=?"
                params.append(value)
        total = self.conn.execute("SELECT count(*) FROM card_assignments"+where,params).fetchone()[0]
        rows = self.conn.execute("""SELECT assignment_id,branch_id,card_id,employee_id,
            assigned_at,returned_at,assigned_by,returned_by,return_reason FROM card_assignments""" + where +
            " ORDER BY assigned_at DESC,returned_at IS NULL DESC,assignment_id LIMIT ? OFFSET ?",
            (*params,limit,offset))
        return CardAssignmentPage(tuple(self._record(row) for row in rows),total,limit,offset)

    def current_summaries(self, branch_id, employee_ids):
        """Bulk current-card summaries in the same employee roster snapshot."""
        from app.models.rfid_card import EmployeeCardSummary, mask_uid
        if not employee_ids:
            return {}
        rows = self.conn.execute("""SELECT a.employee_id,c.card_id,c.card_number,c.uid,c.status
            FROM card_assignments a JOIN rfid_cards c ON c.branch_id=a.branch_id AND c.card_id=a.card_id
            WHERE a.branch_id=? AND a.returned_at IS NULL AND a.employee_id IN ("""
            + ",".join("?" for _ in employee_ids)+")", (branch_id,*employee_ids))
        return {r["employee_id"]:EmployeeCardSummary(r["card_id"],r["card_number"],mask_uid(r["uid"]),r["status"])
                for r in rows}

    def history_details(self, branch_id, *, card_id=None, employee_id=None,
                        start_at=None, end_at=None, limit=100, offset=0):
        """Usage-period overlap query, including deleted employees/accounts."""
        from app.models.rfid_card import CardHistoryItem, CardHistoryPage, EmployeeCardSummary, mask_uid
        from dataclasses import replace
        import re
        if type(limit) is not int or not 1<=limit<=500 or type(offset) is not int or not 0<=offset<=2**31-1:
            raise ValueError("Invalid pagination")
        if any(v is not None and type(v) is not int for v in (start_at,end_at)) or (
                start_at is not None and end_at is not None and start_at>=end_at):
            raise ValueError("Invalid history period")
        if card_id is None and employee_id is None:
            raise ValueError("History scope required")
        where = ["a.branch_id=?"]
        args = [branch_id]
        for key,value in (("card_id",card_id),("employee_id",employee_id)):
            if value is not None:
                where.append("a."+key+"=?")
                args.append(value)
        if start_at is not None:
            where.append("(a.returned_at IS NULL OR a.returned_at>=?)")
            args.append(start_at)
        if end_at is not None:
            where.append("a.assigned_at<?")
            args.append(end_at)
        predicate = " WHERE "+" AND ".join(where)
        total = self.conn.execute("SELECT count(*) FROM card_assignments a"+predicate,args).fetchone()[0]
        rows = self.conn.execute("""SELECT a.*,c.uid,c.card_number,c.status AS card_status,
            e.employee_code,e.name,e.deleted_at AS employee_deleted,
            aa.username AS assign_username,aa.display_name AS assign_name,aa.deleted_at AS assign_deleted,
            ra.username AS return_username,ra.display_name AS return_name,ra.deleted_at AS return_deleted,
            (SELECT l.reason FROM audit_logs l WHERE l.branch_id=a.branch_id
              AND l.target_table='card_assignments' AND l.target_id=a.assignment_id
              AND l.action='ASSIGN' ORDER BY l.created_at,l.audit_id LIMIT 1) AS event
            FROM card_assignments a
            JOIN rfid_cards c ON c.branch_id=a.branch_id AND c.card_id=a.card_id
            JOIN employees e ON e.branch_id=a.branch_id AND e.employee_id=a.employee_id
            LEFT JOIN admin_users aa ON aa.admin_id=a.assigned_by
            LEFT JOIN admin_users ra ON ra.admin_id=a.returned_by"""
            +predicate+" ORDER BY a.assigned_at DESC,a.assignment_id LIMIT ? OFFSET ?",
            (*args,limit,offset))
        def clean(value):
            return "".join(c if c.isprintable() else " " for c in (value or ""))[:500]
        def actor(row,prefix):
            if not row[prefix+"_username"]:
                return "—" if prefix=="return" and row["returned_by"] is None else "계정 정보 없음"
            return clean(row[prefix+"_name"])+" ("+clean(row[prefix+"_username"])+")"+(
                " [삭제됨]" if row[prefix+"_deleted"] is not None else "")
        result=[]
        for row in rows:
            assignment=CardAssignment(**{k:row[k] for k in CardAssignment.__dataclass_fields__})
            reason=clean(assignment.return_reason)
            # No complete physical UID in history, including legacy free-text reasons.
            if row["uid"]:
                reason=re.sub(re.escape(row["uid"]),mask_uid(row["uid"]),reason,flags=re.IGNORECASE)
            reason=re.sub(r"(?<![0-9])[0-9]{10,}(?![0-9])","[번호 비공개]",reason)
            assignment=replace(assignment,return_reason=reason if assignment.return_reason is not None else None)
            card=EmployeeCardSummary(row["card_id"],clean(row["card_number"]),mask_uid(row["uid"]),row["card_status"])
            event=row["event"] if row["event"] in ("RFID_CARD_ASSIGNED","RFID_CARD_REASSIGNED","RFID_CARD_REPLACEMENT_ASSIGNED") else None
            result.append(CardHistoryItem(assignment,card,clean(row["employee_code"]),
                clean(row["name"])+(" [삭제됨]" if row["employee_deleted"] is not None else ""),
                actor(row,"assign"),actor(row,"return"),event))
        return CardHistoryPage(tuple(result),total,limit,offset)

    def employee_candidates(self, branch_id, *, keyword="", limit=50, offset=0, today):
        """One snapshot, paginated lookup including the current card and open shift.

        Includes unavailable non-deleted staff so administrators can see why
        a choice is blocked; all eligibility is checked again by the Service.
        """
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 2**31-1:
            raise ValueError("Invalid pagination")
        where = " WHERE e.branch_id=? AND e.deleted_at IS NULL"
        params = [branch_id]
        if keyword:
            where += " AND (instr(lower(e.employee_code),lower(?))>0 OR instr(lower(e.name),lower(?))>0)"
            params.extend((keyword,keyword))
        total = self.conn.execute("SELECT count(*) FROM employees e"+where,params).fetchone()[0]
        rows = self.conn.execute("""SELECT e.employee_id,e.employee_code,e.name,e.workplace_code,
            e.status,e.hired_on,e.resigned_on,e.revision,
            a.card_id AS current_card_id,c.card_number AS current_card_number,c.status AS current_card_status,
            EXISTS(SELECT 1 FROM attendance_records r WHERE r.branch_id=e.branch_id
              AND r.employee_id=e.employee_id AND r.check_out_at IS NULL AND r.status<>'VOID') AS open_attendance
            FROM employees e LEFT JOIN card_assignments a ON a.branch_id=e.branch_id
              AND a.employee_id=e.employee_id AND a.returned_at IS NULL
            LEFT JOIN rfid_cards c ON c.branch_id=a.branch_id AND c.card_id=a.card_id"""
            +where+" ORDER BY e.employee_code COLLATE NOCASE,e.employee_id LIMIT ? OFFSET ?",
            (*params,limit,offset)).fetchall()
        items = tuple(AssignmentEmployee(**(dict(row)|{"open_attendance":bool(row["open_attendance"])}))
                      for row in rows)
        return AssignmentEmployeePage(items,total,limit,offset,today)

    def latest_return(self, branch_id, card_id, employee_id):
        return self.conn.execute("""SELECT max(returned_at) FROM card_assignments
            WHERE branch_id=? AND (card_id=? OR employee_id=?)""",(branch_id,card_id,employee_id)).fetchone()[0]

    def last_tag(self, branch_id, assignment_id):
        return self.conn.execute("""SELECT max(tagged_at) FROM attendance_events
            WHERE branch_id=? AND assignment_id=?""",(branch_id,assignment_id)).fetchone()[0]

    def _require_write(self):
        if not self.conn.in_transaction or self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Assignment writes require a caller-owned transaction with foreign keys")

    def insert(self, branch_id, assignment_id, card_id, employee_id, assigned_at, admin_id):
        self._require_write()
        self.conn.execute("""INSERT INTO card_assignments(assignment_id,branch_id,card_id,
            employee_id,assigned_at,assigned_by) VALUES(?,?,?,?,?,?)""",
            (assignment_id,branch_id,card_id,employee_id,assigned_at,admin_id))
        return self.get(branch_id,assignment_id)

    def close(self, branch_id, assignment_id, returned_at, admin_id, reason):
        self._require_write()
        result = self.conn.execute("""UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason=?
            WHERE branch_id=? AND assignment_id=? AND returned_at IS NULL""",
            (returned_at,admin_id,reason,branch_id,assignment_id))
        if result.rowcount != 1:
            raise RfidCardConflict()
        return self.get(branch_id,assignment_id)
