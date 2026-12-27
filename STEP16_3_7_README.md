# STEP 16.3.7 — 직원용 GUI 실제 RFID 통합 테스트

## 1. 변경 사항

STEP 16.3.6 및 Windows WAL 재시도 수정본(사용자 측 테스트 통과)을 기준으로 작성한 **테스트 전용 추가 파일**입니다.
운영 코드, AttendanceService, Repository, SQLite 스키마, WAL 설정, 운영 설정, 기존 테스트 코드를 교체하지 않습니다.

- `scripts/employee_gui_hardware_test.py`: 별도 테스트 DB/설정 생성, DB·시스템 로그 검증, 안전한 잠금 장애 재현.
- `tests/test_employee_hardware_integration.py`: Win32 NumLock 상태(`0x8`)의 숫자 키와 Enter를 모의 주입하여 실제 HID 어댑터 → Controller → Service → SQLite → 로그 및 결과 색상 레벨·비프음 요청을 검증.
- `STEP16_3_7_CHECKLIST.md`: 물리 카드/리더기로 테스트할 때 사용하는 결과 기록표.
- `STEP16_3_7_TEST_RESULTS.txt`: 작성 환경에서 실행한 전체 회귀 테스트 결과.

자동 테스트는 Windows 키 이벤트를 모의 재현합니다. 실제 Windows의 장비 드라이버, 포커스, 버튼 모양, 10초짜리 Tk 타이머 실시간 동작, 비프음 청취는 아래 실물 테스트로 확인해야 합니다.
이 단계에서 EXE 재빌드나 DB 마이그레이션은 하지 않습니다.

## 2. 파일 적용 및 자동 테스트

ZIP 안의 경로 그대로 기존 프로젝트 루트에 추가합니다. 이전 단계 파일과 운영 DB는 그대로 둡니다.
기존 Python/가상환경에서 PowerShell을 열어 다음을 실행합니다.

```powershell
python -m unittest discover -s tests -p "test_employee_hardware_integration.py" -v
python -m unittest discover -s tests -v
```

신규 자동 테스트 8개 메서드에 11개 현장 요구 사항이 반영되어 있습니다. 정상 흐름 8개는 한 세션의 subTest로 검증합니다.
자동 자정 테스트는 고정된 KST 23:50과 다음 날 00:05의 모의 시각으로 진행하며 PC 시각을 변경하지 않습니다.
자동 DB 장애 테스트는 실 SQLite 연결에서 테스트에 한해 busy_timeout을 50ms로 줄입니다. 실제 GUI의 설정은 5000ms 그대로입니다.

## 3. 실제 RFID 테스트 준비 (운영 DB 사용 금지)

1. 실제 USB HID 리더기를 연결하고, 기존 운영 CLI/GUI 및 자동 재실행 감독 프로세스를 정상적으로 종료합니다. 운영 중단이 가능한 시간에 진행합니다. 자동 시작 설정 자체는 변경하지 않아도 됩니다.
2. 카드 두 장을 준비합니다(A: 등록 테스트 카드, U: 미등록 테스트 카드).
3. 메모장에 태그하여 각 카드의 UID 숫자와 자동 Enter를 확인합니다. **앞의 0을 보존**하며, 예시 숫자 대신 실제 UID를 사용합니다.
4. 새 테스트 실행을 준비합니다.

```powershell
python -m scripts.employee_gui_hardware_test prepare --registered "0001234567" --unregistered "0007654321"
```

출력된 `RUN_DIR=...`의 경로만 복사하여 아래 변수에 저장합니다.

```powershell
$run = Read-Host "RUN_DIR 경로 (RUN_DIR= 부분 제외)"
```

매번 `data/employee_gui_hardware_tests/<고유 12자리 ID>/` 아래에 독립 파일이 생성됩니다.
A는 가상의 “테스트 직원 A”로 등록되고 U는 생성한 DB에 등록되지 않습니다. 실제 직원 정보는 가져오지 않습니다.

|폴더|용도|
|---|---|
|normal|정상 흐름 1~8번|
|overnight|자정 교차 테스트 9번|
|fault|실 SQLite 쓰기 잠금 테스트 10번|
|missing|DB 연결 시작 실패 테스트 10번 보충 (DB 파일 없음)|
|locks|CLI/GUI 상호 중복 실행 테스트 11번|

각 폴더에는 테스트 설정(`cli_config.json`), 별도 DB(`attendance_hw.db`, missing은 제외), 실행 후 로그/잠금/복구 저널이 존재합니다. 테스트 설정은 HID 모드이며 변경하지 않습니다. 실제 운영 설정인 프로젝트 루트의 `cli_config.json`을 지정하지 마세요.
시험이 중간에 꼬이면 운영 DB나 WAL/SHM 파일을 수정하지 말고, 새 `prepare` 실행으로 새로운 독립 시험을 시작합니다.

## 4. 정상 흐름 (1~8번) — 하나의 GUI 세션에서 순서대로

```powershell
python attendance_gui.py --config "$run\normal\cli_config.json" --no-auto-backup
```

GUI를 활성화한 상태로 사용합니다. **총 8번만** 태그하고 각 결과가 뜬 후 다음 단계로 이동합니다. 3번과 6번의 명시적 요청은 직전 기록된 태그로부터 5초 이상 후에 버튼을 선택하고 태그합니다. 이는 3초 중복 태그 정책과 구분하기 위한 것으로 정책 변경이 아닙니다.

|번호|수행 절차|기대 화면/동작|누적 이벤트|근무 레코드|
|---:|---|---|---:|---|
|1|출근 클릭 → A 태그|테스트 직원 A / 출근 완료, 버튼 초기화|1|OPEN, rev 1|
|2|버튼 클릭 없이 A 재태그|버튼을 눌러주세요.|1|OPEN, rev 1|
|3|1번 이후 5초 이상 → 출근 클릭 → A 태그|관리자 검토 필요 / 이미 출근 상태입니다.|2|OPEN, rev 1|
|4|3번 이후 5초 이상 → 퇴근 클릭 → A 태그|테스트 직원 A / 퇴근 완료, 버튼 초기화|3|COMPLETED, rev 2|
|5|4번 완료 후 3초 → 버튼 클릭 없이 A 재태그|버튼을 눌러주세요. (새 출근 금지)|3|COMPLETED, rev 2|
|6|4번 태그 이후 5초 이상 → 퇴근 클릭 → A 태그|관리자 검토 필요 / 진행 중인 출근 기록이 없습니다.|4|COMPLETED, rev 2|
|7|출근 클릭 → 11초 대기 → 선택 자동 해제 확인 → A 태그|시간 초과 안내 이후 버튼을 눌러주세요.|4|COMPLETED, rev 2|
|8|출근 클릭 → U 태그|미등록 카드, 기록 없음|5|COMPLETED, rev 2|

성공 로그에는 직원명·처리 시각이 표시되어야 합니다. 클릭 비프음과 처리 결과에 따른 비프음 및 색상 차이는 기존 정책대로 확인합니다. 미등록 카드/잘못된 명시 요청은 실패 이벤트로 관리되지만 근무 레코드는 변하지 않습니다.
**버튼 미선택 태그(2·5·7번)는 이벤트도 만들지 않고** 시스템 로그에 TAG_SKIPPED 사유만 남깁니다. 각 결과 후 버튼이 IDLE로 돌아오는 것을 직접 확인합니다.

선택 사항: 각 단계 후 별도 PowerShell에서 아래처럼 조회할 수 있습니다. 해당 단계까지의 증거만 검사합니다. GUI로 돌아올 때 RFID 입력 포커스를 확인하세요. 예: 3단계.

```powershell
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario normal --step 3
```

가장 간편한 방법은 8개를 끝내고 GUI를 X로 정상 종료한 후 단 한 번 검증하는 것입니다.

```powershell
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario normal
```

기대: `evidence_pass: true`, 출퇴근 레코드 1개(COMPLETED, revision=2), 이벤트 5개, journal CLEAN, SQLite integrity 정상, FK 위반 0개. 이벤트 순서는 CHECK_IN → REVIEW/ALREADY_CHECKED_IN → CHECK_OUT → REVIEW/NO_OPEN_SESSION → UNREGISTERED/CARD_NOT_FOUND 입니다.

## 5. 자정 교차 (9번)

이 검증은 실제 KST 자정 전후에 수행합니다. PC 시각이나 DB 시간을 변경하지 않습니다.
```powershell
python attendance_gui.py --config "$run\overnight\cli_config.json" --no-auto-backup
```

- 예: 23:50 출근 버튼 → A 태그; 다음 날 00:05 퇴근 버튼 → A 태그.
- 동일 근무 세션 유지, 정상 퇴근 완료, 근무일은 출근 날짜로 보존되어야 합니다.
- GUI를 정상 종료하고 다음 명령을 실행합니다.

```powershell
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario overnight
```

기대: 이벤트 2개, COMPLETED 레코드 1개, 출근/퇴근 날짜가 다른 날, work_date는 출근일. 자정까지 기다릴 수 없는 날에는 자동 모의 시각 시험만 통과 처리하고 실제 카드는 미실시(NOT RUN)로 남기세요.

## 6. DB 장애 (10번) — 운영 DB에는 절대 적용하지 않기

### A. 실제 쓰기 잠금 (처리 중 DB 장애)

첫 번째 PowerShell에서:
```powershell
python attendance_gui.py --config "$run\fault\cli_config.json" --no-auto-backup
```

GUI의 정상 시작과 입력 대기 상태를 확인합니다. 두 번째 PowerShell에서도 동일한 RUN_DIR을 변수에 넣으세요.
```powershell
$run = Read-Host "RUN_DIR 경로"
python -m scripts.employee_gui_hardware_test hold-lock --run-dir "$run" --seconds 20
```

`LOCK_HELD`가 표시되면 GUI로 돌아가 출근 버튼 클릭 → 3초 안에 A 태그합니다.
- 약 5초 뒤 DB_BUSY 오류가 화면에 발생하고 입력이 차단되어야 합니다.
- **출근 성공 표시/성공 비프음이 없어야 합니다.** 오류 비프음은 정상입니다.
- 잠금 보조 프로세스는 20초 후 ROLLBACK하여 `LOCK_RELEASED`를 표시합니다. 데이터 삭제, DB 파일 삭제, WAL/SHM 삭제, 프로세스 강제 종료는 수행하지 않습니다.
- 잠금이 해제된 뒤 GUI를 정상 종료하고 확인합니다.

```powershell
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario fault
```

기대: 이벤트·근무 레코드 0개, 처리 실패 DB_BUSY, TAG_COMMITTED 없음, 저널 IN_FLIGHT 유지(불명확한 결과로 자동 재시작·재처리 금지). 이 DB를 다시 정상 시험용으로 사용하지 않습니다. 새 prepare를 사용합니다.

### B. DB 파일이 없는 경우 (연결 시작 실패)

```powershell
python attendance_gui.py --config "$run\missing\cli_config.json" --no-auto-backup
$LASTEXITCODE
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario missing
```

기대: 11, STARTUP_ERROR, 사용 가능한 출퇴근 GUI/성공 표시 없음, DB 파일이 새로 생성되지 않음. 파일 삭제로 장애를 유도하지 않습니다(처음부터 없는 DB).

## 7. 동일 DB CLI/GUI 동시 실행 (11번)

두 PowerShell 창 모두 동일한 `$run`을 설정합니다. 카드 태그 없이 진행합니다.
서로 다른 시나리오 설정이 아닌, 반드시 양쪽 모두 **locks** 의 동일 설정으로 실행합니다.

1. 첫 번째 PowerShell:
```powershell
python attendance_gui.py --config "$run\locks\cli_config.json" --no-auto-backup
```
2. GUI가 정상 동작할 때 두 번째 PowerShell:
```powershell
python cli_entry.py --config "$run\locks\cli_config.json"
$LASTEXITCODE
```
기대: STARTUP_ALREADY_RUNNING, 종료 코드 4, 두 번째 출퇴근 입력 대기 프로그램 생성 안 됨. 첫 번째 GUI는 X로 정상 종료.

3. 반대로 첫 번째 PowerShell:
```powershell
python cli_entry.py --config "$run\locks\cli_config.json"
```
4. CLI 입력 대기 화면 확인 후 두 번째 PowerShell:
```powershell
python attendance_gui.py --config "$run\locks\cli_config.json" --no-auto-backup
$LASTEXITCODE
```
기대: 종료 코드 4, 두 번째 프로그램에서 실사용 GUI가 열리지 않음. 첫 번째 CLI Ctrl+C 정상 종료.
CLI의 자동 백업이 실행되더라도 독립 시험 폴더 내에만 기록됩니다.

```powershell
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario locks
```

기대: CLI·GUI 정상 실행 이력(각 1회), 이벤트·레코드 0개, journal CLEAN. 중복 실행 시 콘솔 메시지와 exit code는 직접 확인해야 합니다.

## 8. 결과 해석과 마무리

- 검증 명령의 `evidence_pass: true` = DB·로그 증거 상 통과. `false` = `failures` 배열 안의 메시지를 확인.
- 검증 자체 종료 코드는 0(증거 통과), 1(증거 불일치), 2(설정 또는 조회 오류), 130(중단).
- 실물 결과는 CHECKLIST에 기록합니다. 자동 테스트만으로 실제 USB 장치 동작을 통과 처리하지 않습니다.
- 태그 숫자가 출력되지 않는 경우에만 `python attendance_gui.py --diagnose-hid`로 점검합니다. 진단 화면은 시험 DB에 출퇴근을 저장하지 않습니다.
- 시험 후 모든 프로그램이 정상 종료되어 있는지 확인하고, 기존 운영 설정으로 프로그램을 재실행합니다. 테스트 DB는 기록 보존을 위해 남겨두거나 모든 시험 프로세스가 종료된 뒤 해당 고유 시험 폴더만 별도로 정리합니다.
- 테스트 DB에는 물리 카드 UID가 들어 있으므로 시험 DB, 로그, 백업 및 테스트 실행 폴더는 Git에 커밋하지 마세요.
- 실제 장비 테스트에서 실패하면 먼저 해당 시나리오의 로그(`logs/attendance.log`, `logs/error.log`)와 검증 보고서를 확인합니다. 시험을 통과시키기 위해 운영 로직, WAL 설정, 저널을 임의 수정하지 않습니다.

추천 Git 커밋:
```
test: 직원용 GUI RFID 실기기 통합 테스트 및 검증 도구 추가 (STEP 16.3.7)
```
