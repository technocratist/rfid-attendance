# STEP 20.6~20.7 — RFID 카드 할당·회수·재할당 GUI

## 적용 방법

STEP 20.1~20.5 패치가 적용된 프로젝트의 루트에 ZIP 폴더 구조대로 덮어씁니다.
기존 변경 사항은 먼저 Git에 커밋하거나 별도 백업하십시오. 운영 DB로 직접 테스트하지 마십시오.

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

기존 DB 스키마 v7 및 카드 할당 이력 구조를 그대로 사용합니다. 새로운 마이그레이션,
외부 Python 패키지, RFID 리더기 입력, 운영/테스트 DB 파일 덮어쓰기는 필요하지 않습니다.
관리자 GUI와 기존 Attendance Service의 내부 DB 계약을 유지합니다.

## 20.6 — 직원별 카드 할당

1. 로그인 후 RFID 카드 관리 페이지로 이동합니다.
2. **미할당 카드 조회**를 누르면 사용 가능(ENABLED) + 미할당 조건이 적용됩니다.
3. 지급하려는 카드를 명부에서 선택하고 **할당**을 누릅니다.
4. 직원 선택 목록에서 이름·사번으로 검색하고 지급할 직원을 선택합니다.
5. 현재 지급 카드와 직원 재직 상태를 확인하고 **카드 할당**을 누른 후 저장을 확인합니다.

직원 선택 화면은 한 번의 일관된 DB 조회 트랜잭션에서 현재 할당 카드 번호, 카드 상태,
미종료 근무 여부를 함께 조회합니다. 성명/사번 부분 일치 검색, 50명씩 페이지 이동,
소속 지점, 재직 상태 및 할당 가능 여부를 표시합니다. 삭제된 직원은 검색하지 않습니다.
카드가 이미 지급된 직원, 비활성/퇴직 직원, 입사 예정일 이전/퇴직일 이후 직원,
미종료 근무가 있는 직원은 선택해도 적용 버튼이 비활성화됩니다. 로그인 DB 지점의 직원만
조회합니다. 인사 시스템의 직원 소속 지점은 표시 정보이며 DB 지점 격리 정책을 변경하지 않습니다.

새 할당에는 새로운 assignment_id(UUID), card_id, employee_id, assigned_at, assigned_by가
기록됩니다. 초기 지급은 기존 감사 이벤트 RFID_CARD_ASSIGNED를 기록합니다.
초기 할당에 임의의 사유를 저장하는 신규 컬럼은 추가하지 않았습니다.

## 20.7 — 회수 및 재할당

### 회수
- 할당된 카드 선택 → **회수** → 이전 지급 직원, 할당 시각, 처리 관리자 확인.
- 회수 사유(공백 아닌 1~500자 문자열)를 입력하고 확인합니다.
- 현재 할당 행의 returned_at, returned_by, return_reason만 갱신합니다.
- 비활성 카드도 현재 할당이 있으면 회수할 수 있습니다.
- 기존 할당 UUID와 이전 출퇴근 기록은 보존됩니다.

### 재할당
- 사용 가능한 할당 완료 카드 선택 → **재할당**.
- 새 직원 검색 및 선택, 변경 사유 입력, 기존/새 직원 확인 후 저장합니다.
- 기존 할당 종료 및 신규 할당 생성이 같은 트랜잭션으로 처리됩니다.
- 새로운 관계의 assigned_at은 기존 관계의 returned_at과 동일한 시각으로 기록됩니다.
- 할당/회수 관리자는 세션에서 가져오며 GUI에서 관리자 ID를 임의로 선택하지 않습니다.
- 실제 변경 사유는 종료된 할당 행의 return_reason에 저장됩니다.
- 감사 로그는 기존 고정 이벤트 RFID_CARD_REVOKED / RFID_CARD_REASSIGNED_RETURN /
  RFID_CARD_REASSIGNED를 유지합니다. 원본 UID와 자유 입력 사유를 공통 감사 로그에
  중복 노출하지 않습니다.

## 안전 정책

- 신규 할당/재할당은 ENABLED 카드만 허용합니다.
- 카드 1장당 현재 직원 1명, 직원 1명당 현재 카드 1장을 보장합니다.
- 기존 직원에 미종료 근무가 남아 있을 때 회수·재할당을 차단합니다.
  새로 지급할 직원에게 미종료 근무나 현재 할당이 있어도 차단합니다.
- 조회 시점의 카드 정보, 현재 assignment_id, 새 직원의 revision을 저장 시 비교하여
  다중 관리자 화면에서 오래된 선택에 따른 변경을 차단합니다.
- 실제 작업 직전에 사용자 확인을 받고, 화면 전환/로그아웃/세션 만료 후에는
  이미 닫힌 화면에서 저장하지 않습니다.
- 기존 Service의 트랜잭션 및 제약조건을 활용합니다. 사용자 입력 또는 확인을 기다리는
  동안 DB 쓰기 트랜잭션을 유지하지 않습니다.
- 재할당 실패 시 기존 할당 종료, 신규 할당, 감사 로그 모두 롤백합니다.
- 기존 RFID 출퇴근 이벤트/근무 레코드를 UPDATE/DELETE하지 않습니다.
- 카드 등록용 HID 실행 잠금은 이전 단계 그대로 유지합니다. 할당/회수/재할당 자체는
  물리적 UID 입력을 받지 않으므로 등록용 잠금을 잡지 않습니다. 카드 인계 중에는
  실제 카드를 태그하지 말고, 현장 인계와 DB 작업 완료 시점을 맞추십시오.
  동시 태그와 할당 쓰기는 SQLite의 기존 트랜잭션으로 직렬화됩니다.
  이미 종료된 RFID 출퇴근 기록을 재할당 직원에게 옮기는 기능은 없습니다.
- 작업 후 현재 검색 조건으로 명부를 새로고침합니다. 예를 들어 미할당 필터에서
  할당하면 해당 카드가 목록에 표시되지 않는 것이 정상입니다. 초기화로 모든 카드를 봅니다.
- DB 저장 성공 후 명부 조회 실패는 저장 성공/조회 실패로 구분해 안내합니다.

## 파일 구성

```text
app/
  gui/
    application.py                # 인증된 카드 할당/조회 서비스 연결
    card_assignment.py            # 신규: 직원 선택 및 할당/회수/재할당 폼, 작업 요청
    pages/cards.py                 # 기존 카드 명부의 작업 버튼 및 화면 전환
  models/rfid_card.py              # 직원 선택 및 카드 지급 상태 모델
  repositories/assignment_repository.py # 직원 검색 + 현재 지급 카드 + 미종료 근무 조회
  services/rfid_card_policy.py     # 공통 재직 및 선택 가능 여부 규칙
  services/rfid_card_service.py    # 조회와 저장 직전 스냅샷 검증
tests/
  test_admin_card_assignment_gui.py # 신규 전용 검증
STEP20_06_07_README.md
STEP20_06_07_TEST_RESULTS.txt
```

## Windows 수동 통합 검증

테스트 전용 DB에서 가상 직원 A, B와 카드 001, 002를 준비합니다.

| 순번 | 작업 | 기대 결과 |
|---|---|---|
| 1 | 미할당 카드 조회 | ENABLED 및 미할당 카드만 표시 |
| 2 | 001 선택 후 할당 | 직원 선택 화면이 열림 |
| 3 | 이름/사번 검색 | 해당 직원 및 현재 지급 카드 표시 |
| 4 | A 선택 후 저장 확인 | 001→A, 시각·관리자 기록 |
| 5 | 002에서 A 선택 | 이미 지급됨, 할당 차단 |
| 6 | 001에서 재할당 선택 후 같은 직원 A | 차단 |
| 7 | 001로 A 출근, 퇴근하지 않은 상태에서 회수/재할당 | 미종료 근무 안내 및 차단 |
| 8 | A 퇴근 후 001의 재할당 → B, 사유 입력 | A 할당 종료 + B 신규 지급 |
| 9 | B가 001로 출퇴근 | B에 신규 출퇴근 기록, A의 이전 기록은 보존 |
| 10 | 001 회수 | 사유 입력 필수, 회수 완료 후 미할당 |
| 11 | 001 재지급 | 신규 할당 UUID 생성 |
| 12 | 비활성/퇴직/미래 입사 직원 선택 | 불가 |
| 13 | 할당 확인 취소 | DB 변경 없음 |
| 14 | 다른 메뉴 이동, 로그아웃, 세션 만료 | 미확정 작업 폐기 |
| 15 | 두 관리자에서 동일 카드 변경 | 후행/오래된 정보로 실행한 작업 차단 |
| 16 | 기존 카드 신규 등록 및 UID 입력 | STEP 20.3~20.5 동작 유지 |

## 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_card_assignment_gui.py" -v
python -m unittest discover -s tests -p "test_admin_card_registration_gui.py" -v
python -m unittest discover -s tests -p "test_admin_rfid_card_core.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

Linux 실행 환경은 실제 GUI 화면 및 Windows 실물 카드 리더기를 검증할 수 없습니다.
Windows에서 GUI 통합 테스트와 수동 검증을 마친 뒤 운영에 적용하십시오.

## Git commit

```powershell
git add app/gui/application.py app/gui/card_assignment.py app/gui/pages/cards.py app/models/rfid_card.py app/repositories/assignment_repository.py app/services/rfid_card_policy.py app/services/rfid_card_service.py tests/test_admin_card_assignment_gui.py STEP20_06_07_README.md STEP20_06_07_TEST_RESULTS.txt
git commit -m "feat(rfid): add employee card assignment, return and transactional reassignment"
```

다음 단계: STEP 20.8~20.10 카드 활성화/비활성화, 분실 및 불량 카드 처리, 중복 카드 및 중복 할당 방지 종합 검증.
