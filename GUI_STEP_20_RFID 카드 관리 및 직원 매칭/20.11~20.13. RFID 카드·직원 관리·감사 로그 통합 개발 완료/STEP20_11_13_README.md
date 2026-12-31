# STEP 20.11–20.13 — RFID 카드 이력·직원 관리·감사 로그 통합

## 적용 방법

STEP 20.8~20.10까지 적용된 프로젝트 루트에 ZIP 내부 폴더 구조 그대로 덮어씁니다.
이 패치에는 DB 파일, EXE, 설치 패키지가 포함되지 않습니다. 추가 Python 패키지는 필요하지 않습니다.

**DB 스키마 변경 없음 (v8 유지).** v8의 기존 테이블을 사용합니다. 기존 v4~v7
호환 서비스도 유지하지만 STEP 20 전체 기능의 통합 검증은 v8을 사용합니다.
이전 단계의 v8 변경을 아직 적용하지 않은 경우에는 우선 개발 DB에만 적용합니다.
SQLite 마이그레이션은 DB 접근 중인 CLI/직원용 GUI/관리자 GUI/감독 프로세스를 모두
정상 종료한 다음 수행해야 합니다. 운영 DB 마이그레이션과 직원용 EXE 재배포는 STEP 20.14
통합 검증 시점에 수행한다는 기존 방침을 유지합니다. 구버전 v7 전용 EXE를 v8 DB에 연결하지 마십시오.

## 개발 DB 실행 (PowerShell)

```powershell
python -m scripts.migrate_card_states --db data/attendance_dev_test.db --check
# v7인 경우에만, 백업 확인 및 모든 DB 프로그램 종료 후:
python -m scripts.migrate_card_states --db data/attendance_dev_test.db --apply
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

v8 적용 완료 후에는 마지막 GUI 실행 명령만 필요합니다.
기존 attendance.db, attendance_test_v4.db, attendance_hardware_test.db는 자동으로 수정되지 않습니다.

## 20.11 — 카드 할당 이력

- RFID 카드 관리 → 카드 선택 → **할당 이력**.
- 직원 관리 → 직원 상세 → **RFID 카드 관리**에서 직원별 이전/현재 카드 할당 이력 확인.
- 카드 관리 번호, 마스킹 UID, 사번, 직원 이름, 할당 시각, 회수 시각, 상태, 할당/회수 관리자,
  할당 구분, 회수 사유를 확인할 수 있습니다.
- 날짜 범위는 사용 기간과 겹치는 이력을 조회합니다(회수 시각이 시작일 자정인 이력도 포함).
  미래 날짜는 달력에서 선택할 수 없습니다. 조회 기간 공란은 전체입니다.
- 페이지당 50건, 가로·세로 스크롤. 선택 행 상세 영역에 카드 UUID와 할당 UUID 및 사유 표시.
- 이전 관리자/직원이 논리 삭제된 경우도 이력 보존. 삭제된 계정은 이름 옆에 표시합니다.
- 이름·사번·관리 번호는 현재 저장된 값입니다. 기존 DB에는 당시의 이름·관리 번호 스냅샷이
  없으므로 과거 값처럼 표시하지 않습니다. 안정적인 카드/할당 UUID와 당시 시각·담당자 ID는 보존합니다.
- 과거 할당에 고정 감사 이벤트가 없는 경우 "이력 없음 / 이전 등록"으로 표시합니다.

## 20.12 — 직원 등록과 카드 매칭

### 신규 직원

1. 직원 관리 → 직원 신규 등록.
2. 필수 직원 정보 입력.
3. 선택 사항: **미할당 카드 선택** 또는 **신규 카드 읽기**.
4. 기존 카드는 사용 가능(ENABLED) 및 미할당 상태만 선택할 수 있습니다.
5. 신규 카드는 리더기로 UID를 읽고 관리 번호를 입력한 후 선택합니다.
   이 시점에는 DB를 변경하지 않습니다. 신규 카드 읽기 동안 기존 STEP 20.3의 공통 등록 잠금을 사용합니다.
   직원용 CLI/GUI가 실행 중이면 UID 신규 읽기를 차단합니다. 읽기 화면이 종료되면 잠금을 해제합니다.
6. 직원 등록 화면으로 돌아와 카드 선택을 확인한 후 직원 저장 버튼을 클릭합니다.
7. 직원, 필요 시 신규 카드, 카드 할당 및 감사 로그를 하나의 인증된 SQLite 쓰기 트랜잭션에서 저장합니다.
   그중 하나라도 실패하면 전체 롤백됩니다. 취소 또는 화면 전환 시 작성 중인 카드 정보는 폐기합니다.

카드 선택은 필수가 아닙니다. 기존처럼 직원 정보만 등록할 수 있습니다.
기존 카드 상태/할당/직원 재직·입사일·퇴직일·미종료 근무 조건 및 동시 변경을 저장 시 다시 검사합니다.
미래 입사자 등 현재 할당 자격이 없는 경우 카드 없이 직원만 등록한 후 자격 충족 시 할당하십시오.

### 기존 직원

직원 상세 → RFID 카드 관리에서 현재 카드와 이력을 확인합니다.
미할당 카드 선택/신규 카드 등록·할당/현재 카드 회수를 수행할 수 있습니다.
회수 시 사유 입력과 저장 확인은 필수입니다. 일반 회수의 미종료 근무 차단 정책은 그대로 유지합니다.
재할당은 카드 관리 화면의 기존 재할당 기능을 사용합니다. 분실·파손·불량 및 대체 지급 역시
기존 카드 상태 관리 화면을 사용합니다. 회수나 재할당 이후 이전 직원의 출퇴근 기록은 변경되지 않습니다.

전체 직원 명부에는 카드 관리 번호, 마스킹 UID, 카드 상태 열이 추가됩니다.
같은 읽기 트랜잭션의 일괄 조회로 연동하여 직원별 개별 DB 읽기 반복을 피합니다.
카드 열 정렬, 기존 검색/필터, 근로계약 표시를 유지합니다.

## 20.13 — 감사 로그 및 개인정보

기존 공통 AuditService 및 audit_logs를 사용하며 별도 감사 로그 테이블을 생성하지 않습니다.
카드 등록·관리 번호 수정·상태 변경은 rfid_cards, 할당·회수는 card_assignments 감사 범위입니다.
감사 로그 메뉴에서 RFID 카드 관리 / RFID 카드 할당 업무 유형과 세부 이벤트 유형을 선택합니다.

| 이벤트 코드 | 표시 |
|---|---|
| RFID_CARD_CREATED | 카드 신규 등록 |
| RFID_CARD_UPDATED | 카드 정보 수정 |
| RFID_CARD_ASSIGNED | 카드 할당 |
| RFID_CARD_REVOKED | 카드 회수 |
| RFID_CARD_REASSIGNED_RETURN | 재할당 전 회수 |
| RFID_CARD_REASSIGNED | 카드 재할당 |
| RFID_CARD_ACTIVATED | 카드 활성화 |
| RFID_CARD_DEACTIVATED | 카드 비활성화 |
| RFID_CARD_LOST | 분실 카드 처리 |
| RFID_CARD_DAMAGED | 파손 카드 처리 |
| RFID_CARD_DEFECTIVE | 불량 카드 처리 |
| RFID_CARD_RETIRED | 카드 폐기 |
| RFID_CARD_INCIDENT_RETURN | 사고 카드 회수 |
| RFID_CARD_REPLACEMENT_ASSIGNED | 대체 카드 할당 |

권한:
- 최고/일반 관리자는 자신의 인증된 DB 지점의 직원·카드 업무 및 할당 이력 조회 가능.
- 감사 로그 GUI 및 조회 Service는 기존과 같이 SUPER_ADMIN만 접근 가능.
- 직원 상세의 직원 감사 로그에는 직원 정보/근로계약/해당 직원의 카드 할당·회수 등 이벤트를 표시합니다.
  카드 자체의 설정 변경은 특정 직원의 업무로 소급하지 않고 전체 카드 감사 메뉴에서 확인합니다.

UID 노출 제한:
- 물리 카드 UID 원본은 RFID 처리 호환을 위해 DB에 그대로 저장하며 선행 0 보존.
- 카드/직원 명부, 선택/할당/대체 카드 UI, 할당 이력에는 UID 마지막 4자리만 표시합니다.
  4자리 이하 UID는 전부 마스킹합니다. 신규 등록을 위한 전용 UID 입력칸에서만 전체 UID를 확인합니다.
- 감사 로그에 이미 기록되는 고정 사유 코드, 상태/시각/UUID/담당자 및 변경 필드만 조회 화면에 제공합니다.
  새 로그에는 카드 UID/관리 번호의 원문이나 자유 입력 회수 사유가 저장되지 않습니다.
  기존 로그의 원문은 삭제하거나 다시 작성하지 않고 GUI 출력에서 제외합니다.
- 회수 사유는 업무 이력 테이블에 보존해야 하므로 인증된 카드 이력 화면에서만 표시합니다.
  해당 카드의 UID 및 10자리 이상 숫자열은 마스킹합니다. 개인정보·비밀값을 사유에 입력하지 마십시오.
  감사 로그에는 자유 입력 사유를 표시하지 않습니다.
- UI 마스킹은 DB 파일 암호화나 OS 접근 권한을 대신하지 않습니다.

## 테스트

```powershell
# STEP 20.11~20.13 전용 테스트
python -m unittest discover -s tests -p "test_admin_card_employee_integration.py" -v
# 기존 카드 기능
python -m unittest discover -s tests -p "test_admin_rfid_card_core.py" -v
python -m unittest discover -s tests -p "test_admin_card_registration_gui.py" -v
python -m unittest discover -s tests -p "test_admin_card_assignment_gui.py" -v
python -m unittest discover -s tests -p "test_admin_card_state_integrity.py" -v
# 관리자 GUI 통합
python -m scripts.run_admin_gui_tests --require-gui
# 전체 프로젝트
python -m unittest discover -s tests -v
```

### Windows 수동 테스트 (개발 DB)

| No. | 작업 | 기대 결과 |
|---|---|---|
| 1 | 등록된 미할당 카드 선택 후 직원 신규 등록 | 직원+카드 할당 동시 저장, 명부에 마스킹 UID |
| 2 | 카드 없이 신규 직원 저장 | 정상 등록 |
| 3 | 신규 직원 폼에서 신규 카드 읽기 후 취소 | 카드/직원/할당 추가 없음, 잠금 해제 |
| 4 | 신규 UID 읽기 후 직원 저장 | 카드 신규 등록+직원+할당 동시 저장 |
| 5 | 동일 카드 충돌/중복 UID/비활성 선택 | 저장 전체 차단, 불완전 직원 등록 없음 |
| 6 | 직원 상세 → RFID 카드 관리 | 현재 카드 및 과거 카드 목록 표시 |
| 7 | 기존 직원에게 미할당 또는 신규 카드 지급 | 현재 카드 및 이력 갱신 |
| 8 | 직원 상세 카드 회수(사유 입력) | 현재 미할당, 이전 이력에 회수 담당자/시각/사유 표시 |
| 9 | 동일 카드 다른 직원에게 재할당 | 카드별 이력에 양쪽 직원 표시 |
| 10 | 기간 선택·초기화·이전/다음 페이지 | 조회 조건 반영, 미래 날짜 선택 차단 |
| 11 | 최고 관리자 감사 로그 카드 업무 및 이벤트 선택 | 필터 정상, UID/자유 사유 원문 미표시 |
| 12 | 일반 관리자 로그인 | 직원/카드 업무 가능, 감사 로그 권한 차단 |
| 13 | 등록/이력 팝업 중 로그아웃·화면 전환 | 입력/조회 화면 종료, 저장되지 않음 |
| 14 | 직원용 프로그램 실행 상태에서 신규 카드 읽기 | 공통 실행 잠금으로 시작 차단 |
| 15 | 기존 카드/직원 조회 및 기존 출퇴근 기록 검증 | 기록 보존, 카드 상태 정책 유지 |

STEP 20.14에서 실제 RFID 리더기 및 재빌드한 직원용 CLI/GUI와 통합 검증합니다.

## Git commit

```powershell
git add app tests STEP20_11_13_README.md STEP20_11_13_TEST_RESULTS.txt
git commit -m "feat(rfid): integrate card assignment history, employee enrollment and audit views"
```
