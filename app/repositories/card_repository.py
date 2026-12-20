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
