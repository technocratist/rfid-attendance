"""RFID 카드 조회 Repository."""

import sqlite3


class CardRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        # Service에서 전달한 공통 연결을 사용한다.
        # Repository에서 새 연결을 생성하거나 commit하지 않는다.
        self.conn = conn

    def get_card_by_uid(
        self, branch_id: str, uid: str
    ) -> sqlite3.Row | None:
        """지점과 UID로 카드 1건을 조회한다. 미등록이면 None."""

        # UID를 int로 변환하지 않고 문자열 그대로 비교한다.
        # ENABLED, LOST, DISABLED, RETIRED를 모두 조회해야
        # Service에서 미등록 카드와 사용 불가능한 카드를 구분할 수 있다.
        cursor = self.conn.execute(
            """
            SELECT card_id, branch_id, uid, card_number, status,
                   created_at, updated_at
            FROM rfid_cards
            WHERE branch_id = ? AND uid = ?
            """,
            (branch_id, uid),
        )
        return cursor.fetchone()

    def get_card_by_id(
        self, branch_id: str, card_id: str
    ) -> sqlite3.Row | None:
        """지점 및 고유 카드 ID로 조회한다."""
        cursor = self.conn.execute(
            """
            SELECT card_id, branch_id, uid, card_number, status,
                   created_at, updated_at
            FROM rfid_cards
            WHERE branch_id = ? AND card_id = ?
            """,
            (branch_id, card_id),
        )
        return cursor.fetchone()

    def get_cards_by_number(
        self, branch_id: str, card_number: str
    ) -> list[sqlite3.Row]:
        """관리번호가 같은 카드 목록을 조회한다(분실/폐기 이력 포함)."""

        # 관리번호는 분실/폐기 후 재사용할 수 있으므로
        # 하나가 아닌 목록을 반환한다.
        cursor = self.conn.execute(
            """
            SELECT card_id, branch_id, uid, card_number, status,
                   created_at, updated_at
            FROM rfid_cards
            WHERE branch_id = ? AND card_number = ?
            ORDER BY created_at DESC, card_id
            """,
            (branch_id, card_number),
        )
        return cursor.fetchall()


# Keep the legacy CardRepository reads unchanged for AttendanceService.
from app.models.rfid_card import (
    RfidCard, CardAssignment, CardRegistryItem, CardRegistryPage, RfidCardConflict,
)


class RfidCardRepository(CardRepository):
    """Admin repository on caller-owned connection; no autonomous commits."""

    @staticmethod
    def _record(row):
        return None if row is None else RfidCard(**dict(row))

    def get(self, branch_id, card_id):
        return self._record(self.get_card_by_id(branch_id, card_id))

    def by_uid(self, branch_id, uid):
        return self._record(self.get_card_by_uid(branch_id, uid))

    def by_number(self, branch_id, card_number):
        return tuple(self._record(row) for row in self.get_cards_by_number(branch_id, card_number))

    def uid_taken(self, branch_id, uid):
        # Some pre-management fixtures/manual SQL may have stored a noncanonical
        # UID. Do not create a second physical card after uppercasing it.
        return self.conn.execute("""SELECT 1 FROM rfid_cards WHERE branch_id=?
            AND upper(trim(uid,char(32)||char(9)||char(13)||char(10)))=? LIMIT 1""",
            (branch_id,uid)).fetchone() is not None

    def live_number_taken(self, branch_id, card_number, *, exclude=None):
        return self.conn.execute("""SELECT 1 FROM rfid_cards
            WHERE branch_id=? AND card_number=? AND status IN ('ENABLED','DISABLED')
              AND (? IS NULL OR card_id<>?) LIMIT 1""",
            (branch_id, card_number, exclude, exclude)).fetchone() is not None

    def _require_write(self):
        if not self.conn.in_transaction or self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Card writes require a caller-owned transaction with foreign keys")

    def insert(self, branch_id, card_id, data):
        self._require_write()
        self.conn.execute("""INSERT INTO rfid_cards(card_id,branch_id,uid,card_number,status)
            VALUES(?,?,?,?,?)""", (card_id, branch_id, data.uid, data.card_number, data.status))
        return self.get(branch_id, card_id)

    def update(self, branch_id, card_id, *, card_number, status, expected):
        self._require_write()
        current = self.get(branch_id, card_id)
        if current is None or current != expected:
            raise RfidCardConflict()
        # UID and branch are immutable. The transaction holds the writer lock.
        result = self.conn.execute("""UPDATE rfid_cards SET card_number=?, status=?, updated_at=max(unixepoch(),updated_at+1)
            WHERE branch_id=? AND card_id=?""", (card_number, status, branch_id, card_id))
        if result.rowcount != 1:
            raise RfidCardConflict()
        return self.get(branch_id, card_id)

    REGISTRY_SORTS = {
        "uid": "c.uid", "number": "c.card_number", "employee": "e.name",
        "employee_code": "e.employee_code", "workplace": "e.workplace_code",
        "status": "c.status", "assignment": "CASE WHEN a.assignment_id IS NULL THEN 0 ELSE 1 END",
        "display": "v.display_status",
    }

    def registry(self, branch_id, *, keyword="", status=None, assigned=None, workplace=None,
                 sort_by="number", descending=False, limit=100, offset=0, include_uid=True):
        """Use the existing view, not a separate interpretation of card status."""
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 2**31-1:
            raise ValueError("Invalid pagination")
        if sort_by not in self.REGISTRY_SORTS or type(descending) is not bool:
            raise ValueError("Invalid registry ordering")
        if type(include_uid) is not bool or (not include_uid and sort_by == "uid"):
            raise ValueError("Invalid UID lookup policy")
        order = self.REGISTRY_SORTS[sort_by]
        direction = "DESC" if descending else "ASC"
        where = " WHERE v.branch_id=?"
        params = [branch_id]
        if keyword:
            # Literal substring search; '%' and '_' are not wildcard queries.
            where += " AND ("
            if include_uid:
                where += "instr(upper(v.uid),upper(?))>0 OR "
                params.append(keyword)
            where += """instr(lower(v.card_number),lower(?))>0
                OR instr(lower(coalesce(e.name,'')),lower(?))>0
                OR instr(lower(coalesce(e.employee_code,'')),lower(?))>0)"""
            params.extend([keyword]*3)
        if status is not None:
            where += " AND v.card_status=?"
            params.append(status)
        if assigned is not None:
            where += " AND v.assignment_id IS " + ("NOT NULL" if assigned else "NULL")
        if workplace is not None:
            where += " AND coalesce(e.workplace_code,'')=?" if workplace else " AND e.employee_id IS NOT NULL AND coalesce(e.workplace_code,'')=?"
            params.append(workplace)
        base = """ FROM v_card_registry v
            JOIN rfid_cards c ON c.card_id=v.card_id AND c.branch_id=v.branch_id
            LEFT JOIN card_assignments a ON a.assignment_id=v.assignment_id AND a.branch_id=v.branch_id
            LEFT JOIN employees e ON e.employee_id=v.employee_id AND e.branch_id=v.branch_id"""
        total = self.conn.execute("SELECT count(*)" + base + where, params).fetchone()[0]
        rows = self.conn.execute("""SELECT c.card_id,c.branch_id,c.uid,c.card_number,c.status,
            c.created_at,c.updated_at,a.assignment_id,a.employee_id,a.assigned_at,a.returned_at,
            a.assigned_by,a.returned_by,a.return_reason,e.employee_code,e.name AS employee_name,
            e.workplace_code,e.status AS employee_status,v.display_status""" + base + where +
            f" ORDER BY ({order}) IS NULL, ({order}) COLLATE NOCASE {direction}, c.card_id LIMIT ? OFFSET ?",
            (*params,limit,offset))
        items = []
        for row in rows:
            card = RfidCard(**{k:row[k] for k in RfidCard.__dataclass_fields__})
            assignment = None
            if row["assignment_id"] is not None:
                assignment = CardAssignment(**{k:row[k] for k in CardAssignment.__dataclass_fields__})
            items.append(CardRegistryItem(card, assignment, row["employee_code"], row["employee_name"],
                         row["workplace_code"], row["employee_status"], row["display_status"]))
        return CardRegistryPage(tuple(items),total,limit,offset)
