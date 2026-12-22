# STEP 16.3.1 — 출퇴근 Service 확장

## 개발 범위

STEP 16.2까지의 프로젝트를 기준으로 작성한 증분 패치입니다.
기존 CLI의 자동 출퇴근 전환은 유지하고, 추후 직원용 Tkinter GUI에서
명시적으로 출근 또는 퇴근을 요청할 수 있도록 Service를 확장합니다.
이번 단계에는 실제 GUI, 버튼 상태 관리, RFID GUI 입력, Windows GUI
EXE 빌드가 포함되지 않습니다(STEP 16.3.2 이후).

## 변경 파일

- app/services/attendance_service.py: AttendanceAction 타입 및 명시적 처리 분기
- app/cli/error_handler.py: 개인정보가 제거된 파일 로그에 두 신규 사유 코드 허용
- tests/test_attendance_actions.py: STEP 16.3.1 신규 자동화 테스트 32개
- STEP16_3_1_README.md: 적용/검증 방법
- STEP16_3_1_TEST_RESULTS.txt: 실제 테스트 실행 결과

Repository, SQLite schema_v1.sql, CLI 진입점, 백업/복구, 자동 실행,
기존 테스트는 변경하지 않았습니다. DB 마이그레이션/초기화는 불필요하며
운영 DB 파일을 ZIP에 포함하지 않았습니다.

## 적용

1. 기존 운영 CLI가 실행 중이라면 태그 대기 중 정상 종료합니다.
2. STEP 16.2까지 적용된 프로젝트 루트에 ZIP을 풀어 변경 파일을 반영합니다.
   로컬에서 직접 변경한 파일이 있다면 먼저 diff를 확인하십시오.
3. 아래 테스트를 실행합니다. 테스트는 임시 DB를 생성하고 제거하며
   운영 data/attendance.db에는 접근하지 않습니다.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_attendance_actions.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

기존 Rich 회귀 테스트에 필요한 패키지가 설치되지 않았다면

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-step16.1.txt
```

## Service API

```python
# Existing CLI; same behavior and call shape as previous versions.
result = service.process(scan)
# Same as above.
result = service.process(scan, action="AUTO")

# Future employee GUI:
result = service.process(scan, action="CHECK_IN")
result = service.process(scan, action="CHECK_OUT")
```

action은 키워드 전용이며 정확히 AUTO/CHECK_IN/CHECK_OUT만 허용합니다.
None, IDLE, 오타, 잘못된 타입 등은 ValueError로 거부되며, DB 트랜잭션
시작이나 시계 갱신 전에 거부됩니다. 잘못된 값을 AUTO로 대체하지 않습니다.
미선택 상태의 GUI는 Service를 호출하지 않도록 다음 단계에서 구현해야 합니다.
기본값 AUTO는 기존 CLI 호출부를 그대로 유지하기 위한 것입니다.

## 정상 및 거부 정책

기존 카드/단말/직원 유효성, 소속, 재직 기간, MANUAL_TEST, 시간 이상 차단,
중복 태그 등의 검증을 통과한 경우에만 다음 상태 전환이 검토됩니다.

| 요청 | 미종료 근무 세션 없음 | 정상 미종료 근무 세션 존재 |
|---|---|---|
| AUTO | CHECK_IN | CHECK_OUT |
| CHECK_IN | CHECK_IN | REVIEW / ALREADY_CHECKED_IN |
| CHECK_OUT | REVIEW / NO_OPEN_SESSION | CHECK_OUT |

- 두 신규 REVIEW 사유는 attendance_events에 저장하되 attendance_records는
  INSERT/UPDATE하지 않습니다. 기존 outcome 제약 및 reason 컬럼을 활용합니다.
- 미종료 세션이 지나치게 길거나 이미 REVIEW 상태이면 기존
  SESSION_REQUIRES_REVIEW를 반환합니다. 시간 역전/시계 차단도 우선합니다.
- 기존 중복 방지 시간(초기 기본값 3초)이 우선합니다.
  중복 구간 내에는 버튼 종류와 무관하게 DUPLICATE / RECENT_TRANSITION입니다.
  반복 태그는 기존 슬라이딩 윈도우 정책을 따릅니다.
- 새로 추가한 두 잘못된 모드 거부 이벤트만은 그 자체로 중복 방지 시간을
  연장하지 않으므로, 최근 정상 태그/중복 태그가 없다면 직원이 잘못 선택한
  버튼을 곧바로 수정할 수 있습니다. 기존 AUTO의 중복 정책은 그대로입니다.
- 자정을 넘긴 근무도 기존 근무 세션(출근일 work_date)을 닫습니다.
- 기존 16시간 검토 기준은 그대로 적용하며 법적 근로시간 계산과는 별개입니다.
- BEGIN IMMEDIATE 내부에서 상태 확인, 이벤트 저장 및 출퇴근 기록 변경을
  수행합니다. 쓰기 실패 시 함께 롤백하고, 저장 후 메모리 갱신 장애는
  PostCommitStateError로 구분합니다.
- 파일 로그에는 새 사유 코드가 남으며 카드 UID/직원명 등의 개인정보는
  기존 정책대로 기록하지 않습니다.

## 제한 사항 및 후속 개발

- 아직 GUI가 없으므로 버튼 미선택/타임아웃/포커스 및 전용 명시적 호출은
  후속 STEP 16.3.2~4에서 구현합니다. 이 단계만 적용해서 기존 CLI를
  사용할 경우 AUTO 전환 자체는 그대로이며, 3초가 지난 재태그의 자동
  전환 문제를 CLI에서 제거한 것은 아닙니다.
- 명시적인 요청의 성공 outcome 또는 거부 reason은 DB에 기록되지만,
  별도 요청 action 컬럼이나 GUI/CLI 화면 종류를 기록하지 않습니다.
- 기존 Windows cli.exe는 빌드 시점의 소스를 내장하고 있습니다. 본 패치는
  Python 소스용이며, 해당 변경 내용이 기존 바이너리에 자동 반영되지는
  않습니다. 새 패키지에 반영하려면 STEP 16.2 빌드 절차를 따르십시오.
- 실제 Windows EXE/물리 RFID 검증은 이번 Service 단위 개발 범위에 없습니다.

## Git commit 추천

```bash
git add app/services/attendance_service.py app/cli/error_handler.py tests/test_attendance_actions.py STEP16_3_1_README.md STEP16_3_1_TEST_RESULTS.txt
git commit -m "feat: support explicit check-in and check-out attendance actions"
```
