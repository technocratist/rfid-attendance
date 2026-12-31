# STEP 20.1~20.2 — RFID 카드 Repository / Service 코어

## 적용 기준 및 DB 호환성

- STEP 19.20까지 적용된 프로젝트에 ZIP의 파일을 루트 기준으로 덮어씁니다.
- 기존 SQLite v7 스키마 유지. DDL, user_version, 운영 DB, 개발 DB, CLI/직원용 GUI 코드는 변경하지 않습니다.
- 새 관리자 서비스는 완전한 v4~v7 호환 구조를 요구합니다. 이번 단위 및 통합 테스트는 v7에서 실행합니다.
- 실제 관리자 DB 작업은 기존 AdminSessionAccess의 발급된 로그인 세션으로만 수행합니다. 서비스가 임의의 지점 및 관리자 ID를 입력받지 않습니다.
- 실제 RFID 장치, GUI, 추가 패키지는 필요하지 않습니다.

## 파일 구성

- app/models/rfid_card.py (신규): 카드, 등록 입력, 할당, 명부, 페이지, 업무 예외
- app/services/rfid_card_policy.py (신규): 공통 RFID 리더 UID 검증 재사용, 텍스트/상태/페이징 검증
- app/services/rfid_card_service.py (신규): 인증 기반 카드 관리 및 할당, 이력, 감사 로그, 트랜잭션
- app/repositories/card_repository.py (확장): 기존 CardRepository 조회 API 보존, RfidCardRepository 추가
- app/repositories/assignment_repository.py (확장): 기존 AssignmentRepository 조회 API 보존, CardAssignmentRepository 추가
- app/database/schema_versions.py (확장): 기존 출퇴근 스키마 검사 유지, 카드 관리 스키마 검사 추가
- scripts/demo_rfid_card_core.py (신규): 임시 v7 DB의 독립 실행 데모
- tests/test_admin_rfid_card_core.py (신규): 단위 및 SQLite/AttendanceService 연동 테스트
- STEP20_01_02_README.md
- STEP20_01_02_TEST_RESULTS.txt

## DB 구조 검토

| 객체 | 정책 |
| --- | --- |
| rfid_cards | card_id UUID, 물리적 UID 문자열, 카드 관리 번호 문자열, DB 지점, 상태 |
| card_assignments | 새로운 할당 UUID, 직원/카드/지점, 시작·종료 epoch 초, 수행자, 회수 사유 |
| v_card_registry | 카드 상태와 현재 할당 직원 및 표시 상태 조회 |
| UNIQUE(branch_id,uid) | UID 유일성은 기존 구조대로 지점별. 동일 물리 UID를 다른 지점 DB/지점에 등록하는 전역 금지는 이번 범위 아님 |
| uq_card_live_number | ENABLED/DISABLED 카드의 지점별 관리 번호 중복 방지. LOST/RETIRED 이력의 관리 번호는 재사용 가능 |
| uq_assignment_active_card / uq_assignment_active_employee | returned_at IS NULL 행이 카드/직원마다 최대 1건 |
| cards_identity_no_update | UID 및 지점 변경 금지 |
| assignment_identity_no_update | 할당 고유 관계 및 이전 종료 이력 변경 금지 |
| assignment_valid_insert | 활성 직원과 ENABLED 카드, 할당 기간 겹침 차단 |
| cards_close_assignment_first / employee_close_assignment_first | 분실·폐기 및 퇴직 전에 회수 강제 |

관리자 카드 Repository는 구체적인 테이블·열·뷰·인덱스·트리거의 존재 및 핵심 인덱스의 고유/부분 여부와 열 구성을 확인합니다. 모든 기존 트리거의 SQL 본문과 인덱스 조건을 완전하게 비교하는 스키마 감사는 아니며, 기존 v7 정의를 그대로 사용합니다.

UID는 기존 리더와 동일한 ASCII 16진수 1~128자, ASCII 앞뒤 공백 제거, 영문 대문자 정규화입니다. 정수 변환을 하지 않아 선행 0이 보존됩니다. 비정규화된 구형 UID가 직접 SQL로 등록된 경우 신규 중복 등록은 방지하되, 기존 행을 자동 수정하거나 출퇴근에서 검색 정책을 변경하지 않습니다. 기존 데이터가 비정규 UID라면 관리자 검토가 필요합니다.

카드 상태의 기존 값 `ENABLED`, `DISABLED`, `LOST`, `RETIRED`를 유지합니다. 요구 명세의 ACTIVE/INACTIVE는 각각 ENABLED/DISABLED에 대응합니다. DAMAGED/DEFECTIVE 독립 상태와 대체 발급은 STEP 20.8~20.10 범위입니다. 등록 시 ENABLED 또는 DISABLED만 허용, RETIRED 상태는 재활성화 불가. LOST 회복은 관리 번호 충돌 및 다른 제약을 확인한 후 가능하며, 과거 할당은 자동 복원하지 않습니다.

## Service API (정상적인 관리자 로그인 세션에서만)

```python
from app.models.rfid_card import RfidCardInput
from app.services.rfid_card_service import RfidCardService

# access: AdminSessionAccess(auth, auth.login(username, password))
service = RfidCardService(access)
# 아래 예시는 별도 테스트 DB 및 가상 직원 ID를 사용하는 예시입니다.
card = service.register(RfidCardInput("0009062148", "001"))
record = service.get(card.card_id)
found = service.get_by_uid("0009062148")
number_rows = service.get_by_number("001")
page = service.search(status="ENABLED", assigned=False, limit=50)
updated = service.update(card.card_id, card_number="009", expected=record)
# employee_a_id / employee_b_id: 테스트 지점에 등록된 현재 재직 직원 UUID
first = service.assign(updated.card_id, employee_a_id)
current = service.current_assignment(updated.card_id)
employee_current = service.current_for_employee(employee_a_id)
second = service.reassign(updated.card_id, employee_b_id,
    expected_assignment_id=first.assignment_id, reason="인사 이동")
closed = service.revoke(updated.card_id,
    expected_assignment_id=second.assignment_id, reason="카드 회수")
history = service.history(card_id=updated.card_id)
by_employee = service.history(employee_id=employee_a_id)
disabled = service.set_status(updated.card_id, "DISABLED", expected=updated)
```

| 메서드 | 설명 |
| --- | --- |
| branch_info() | 인증 세션의 DB 지점 |
| register(RfidCardInput) | UID/관리 번호/초기 상태 검증 및 등록 |
| get(card_id), get_by_uid(uid), get_by_number(card_number) | 단일 카드 또는 번호별 과거/현재 카드 조회 |
| search(keyword, status, assigned, limit, offset) | VIEW 기반 명부 및 현재 직원 코드/이름/소속 조회 |
| update(card_id, card_number=..., expected=...) | 번호 수정. UID/소속 변경 불가. 조회한 기존 객체로 stale 변경 방지 |
| set_status(card_id, status, expected=...) | 기존 스키마 상태 기반 변경 |
| assign(card_id, employee_id) | 사용 가능 카드 및 현재 재직 직원에 한해 할당 |
| current_assignment(card_id), current_for_employee(employee_id) | 현재 미회수 할당 조회 |
| revoke(card_id, expected_assignment_id=..., reason=...) | 기존 할당 종료(행 삭제 없음) |
| reassign(card_id, employee_id, expected_assignment_id=..., reason=...) | 기존 종료와 신규 할당을 원자적으로 처리 |
| history(card_id=... / employee_id=..., limit, offset) | 과거 및 현재 할당 조회, 논리 삭제된 직원의 과거 이력도 조회 가능 |

## 트랜잭션 및 운영 정책

- 인증된 같은 지점의 ADMIN/SUPER_ADMIN만 작업 가능. 세션 재검증은 기존 인증 서비스와 동일.
- BEGIN IMMEDIATE가 기존 출퇴근 Service의 쓰기 트랜잭션과 직렬화. Repository는 commit/rollback/새 연결을 하지 않습니다.
- 등록/수정/할당/회수/재할당의 감사 로그는 실제 변경과 함께 커밋됩니다. 재할당 시 이전 종료와 신규 할당, 두 감사 로그까지 모두 성공하거나 롤백됩니다.
- 할당·회수 시각은 시스템 UTC epoch 초 단위로 자동 기록합니다. 과거 할당/태그보다 시계가 역행하면 회수를 차단합니다. 같은 초의 할당·회수 시각도 기존 DB가 허용합니다. 실제 카드 전달 중 태그가 들어오지 않도록 직원용 입력을 일시 중지하고, HID 등록 모드 충돌 방지는 후속 단계에서 구현합니다.
- 기존 카드 상태와 직원 할당 상태는 분리합니다. DISABLED 카드가 기존 직원에게 남아 있을 수 있으며, 그 경우 카드나 직원의 추가 할당은 차단됩니다.
- 입사일 전 또는 퇴직일 후, 휴직/퇴직/논리삭제 직원 및 미종료 근무 직원에게 신규 할당하지 않습니다.
- 미종료 근무 상태에서 정상적인 카드 회수/재할당/비활성화는 차단합니다. LOST/RETIRED로 변경하기 전 기존 할당을 회수해야 합니다. 긴급 분실 차단과 미종료 근무 예외 처리(카드 분실 상황에서 정상 판정이 불가능한 경우)는 STEP 20.8~20.10 및 STEP 23에서 확장 검토합니다. 현 단계만으로 긴급 분실 업무를 운영하지 마세요.
- 기존 UID의 물리적 카드 정보를 수정하거나, 종료한 할당을 덮어쓰거나 삭제하지 않습니다.
- 관리 번호와 UID는 별개의 문자열. 기존 DB의 번호 비교는 대소문자를 구분하며, 문자열 번호의 선행 0도 보존합니다.
- 실제 출퇴근, 근로계약, 급여 데이터의 수정은 수행하지 않습니다.
- 현재 카드 조회 객체를 expected로 넘겨 변경 충돌을 검사합니다. 기존 DB는 카드 revision 칼럼이 없으므로 동일 값으로 되돌아오는 ABA 변경까지 별도로 검출하지는 않습니다.
- 감사 로그의 기존 action(CREATE/UPDATE/ASSIGN/RETURN) 및 reason(RFID_CARD_*)을 이용합니다. UID 필드는 감사 스냅샷에서 제외되고, 자유 회수 사유는 card_assignments.return_reason에 보존되나 감사 로그에 복제되지 않습니다. 카드 관리 번호는 기존 공개 감사 항목이므로 UID를 관리 번호에 복사하지 않도록 합니다. 감사 로그 GUI의 새 카테고리, 이벤트 표시 및 직원별 조회는 STEP 20.13에서 연결합니다.

## 실제 DB 무변경 데모

프로젝트 루트에서:

```powershell
python -m scripts.demo_rfid_card_core
```

신규 임시 v7 DB에 가상 관리자/가상 직원 2명/가상 카드 1장을 생성한 뒤 등록→할당→수정→재할당→회수→명부 및 이력 조회→무결성 검사까지 수행하고 DB를 제거합니다. 인수로 운영 DB를 받지 않습니다. 마지막 줄 DEMO_OK이면 성공입니다.

## 테스트 실행

```powershell
python -m unittest discover -s tests -p "test_admin_rfid_card_core.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

기존 GUI 수동 확인은 운영 DB가 아닌 사용자의 기존 개발 DB에서 합니다.

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

이번에는 카드 관리 GUI 자체는 아직 구현하지 않습니다. 신규 카드 기능은 데모와 전용 테스트에서 확인합니다.

## 커밋 권장 메시지

```powershell
git commit -m "feat(rfid): add authenticated card repositories and assignment service"
```
