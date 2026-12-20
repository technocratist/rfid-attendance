"""STEP 05: UID → 카드 → 지급 이력 → 직원 조회 테스트 (DB 변경 없음)."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from app.database.connection import DEFAULT_DB_PATH, get_connection
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.card_repository import CardRepository
from app.repositories.employee_repository import EmployeeRepository


# STEP 04에서 등록한 테스트 지점 ID.
# 다른 지점이면 --branch-id 옵션으로 지정한다.
TEST_BRANCH_ID = "10000000-0000-4000-8000-000000000001"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    # UID는 str로 유지한다. 기본값은 seed SQL의 첫 번째 예시 카드.
    parser.add_argument("uid", nargs="?", default="0001234567")
    parser.add_argument("--branch-id", default=TEST_BRANCH_ID)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    args = parser.parse_args()

    print("=" * 52)
    print("STEP 05 - RFID Repository 조회 테스트")
    print(f"DB 경로: {args.db.resolve()}")
    print(f"지점 ID: {args.branch_id}")
    print(f"조회 UID: {args.uid!r}")
    print("=" * 52)

    try:
        # 프로그램이 조회하는 동안 기존 DB를 수정하지 않는다.
        with closing(get_connection(args.db, read_only=True)) as conn:

            cards = CardRepository(conn)
            assignments = AssignmentRepository(conn)
            employees = EmployeeRepository(conn)

            # 1. UID -> RFID 카드
            card = cards.get_card_by_uid(args.branch_id, args.uid)
            if card is None:
                print("[조회 결과] 해당 지점에 등록되지 않은 UID입니다.")
                return 0

            print(f"[카드] 관리번호: {card['card_number']}")
            print(f"[카드] 상태: {card['status']}")

            # 2. 카드 ID -> 종료되지 않은 지급 이력
            assignment = assignments.get_active_assignment(
                args.branch_id, card["card_id"]
            )
            if assignment is None:
                print("[지급 이력] 현재 활성 지급 관계가 없습니다.")
                return 0

            print(f"[지급 이력] ID: {assignment['assignment_id']}")

            # 3. 지급 이력의 직원 ID -> 직원 정보
            employee = employees.get_employee(
                args.branch_id, assignment["employee_id"]
            )
            if employee is None:
                print("[오류] 지급 이력과 일치하는 직원을 찾을 수 없습니다.")
                return 1

            print(f"[직원] ID: {employee['employee_code']}")
            print(f"[직원] 이름: {employee['name']}")
            print(f"[직원] 상태: {employee['status']}")
            print("[조회 완료] 출퇴근 기록은 생성하지 않았습니다.")

    except (sqlite3.Error, OSError, RuntimeError) as error:
        print(f"[FAIL] 조회 실패: {error}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
