# STEP 16 — CLI 재실행 및 장애 복구 테스트

## 범위 및 설치

STEP 14 백업 및 STEP 15 자동 실행 호환판을 기반으로 한다. ZIP을 기존 프로젝트
루트에 풀면 테스트, 읽기 전용 진단 도구 및 설명서가 추가된다. 기존 출퇴근
Service, CLI, 자동 실행 스크립트, 운영 DB, DB 스키마는 변경하지 않는다.
Python 3.12+, 표준 라이브러리만 사용한다.

기존 참조 백업 테스트 외에 STEP 14 실제 create_snapshot / verify_snapshot /
restore_snapshot을 사용하는 장애 통합 테스트 2개를 추가했다. STEP 14 모듈과
STEP 15 런처가 설치되어 있어야 한다. 자동 백업 및 복구 기능 자체는 STEP 14
ZIP에서 제공한다. 이 ZIP은 운영 로직을 변경하지 않는다.

## 자동 테스트 실행

프로젝트 루트에서:

    python -m unittest discover -s tests -p test_cli_recovery.py -v
    python -m unittest discover -s tests -v

새 테스트는 각각 TemporaryDirectory 내부에 가짜 RFID와 직원 정보로 SQLite
DB를 만들고, 별도 Python 프로세스로 기존 attendance_cli.py를 실행한다.
시각 재현을 위해 테스트 프로세스 안에서만 입력 시각과 ClockMonitor를
제어한다. 시스템 시계, 실제 RFID, 실제 Windows 작업 스케줄러를 변경하지 않는다.
COMMIT 직전·직후의 장애는 독립 테스트 프로세스를 지정한 지점에서 대기시킨 후
강제 종료하여 재현한다. 종료 후 임시 DB 상태를 새 연결로 검사한다.
중복 실행 검사는 STEP 15 런처를 실제 별도 프로세스로 실행하되 콘솔 검증은
테스트용으로 대체한다. 로그 및 잠금 파일도 해당 임시 경로에 격리한다.
운영 DB나 운영 프로세스를 대상으로 강제 종료·손상·잠금 테스트를 하지 않는다.

## 테스트 결과

Linux / Python 3.12 환경:
- 원본 STEP 16에서 150개 통과 (기존 126개 + 신규 24개).
- 이번 통합판은 STEP 16 전용 26개 테스트(기존 24개 + STEP 14 연계 2개).
- 전체 통합 검증 결과 및 환경은 STEP16_TEST_RESULTS.txt에 기록한다.
- 전체 테스트 실행 기록은 STEP16_TEST_RESULTS.txt 참조.
- 실제 Windows Task Scheduler 등록, Windows msvcrt 잠금, 전원/저장장치
  장애, RFID 하드웨어 및 비프음은 미검증이다.
- COMMIT 경계 테스트는 프로세스 강제 종료이며 실제 갑작스러운 전원 차단이나
  디스크 물리 고장까지 보증하지 않는다.

| 시나리오 | 예상 및 관찰 결과 |
|---|---|
| 출근 후 CLI 정상 종료·재실행 | 같은 OPEN 레코드가 COMPLETED로 변경 |
| 반복 태그 후 재실행 | DB에 저장된 슬라이딩 중복 방지 구간 유지 |
| 0시 경과 후 재실행 | 원래 출근 work_date 유지, 같은 레코드 퇴근 |
| 최대 근무시간 초과 | REVIEW, OPEN 세션 자동 종료 금지 |
| 출근 COMMIT 직전 강제 종료 | 미완료 이벤트/근태 롤백 |
| 퇴근 COMMIT 직전 강제 종료 | 기존 OPEN 세션 유지 |
| 출근 COMMIT 직후, 로그 전 강제 종료 | CHECK_IN 및 OPEN 보존; 로그 누락 가능 |
| 퇴근 COMMIT 직후 강제 종료 | COMPLETED 및 기존 퇴근 시각 보존 |
| COMMIT 실패, 제약조건 오류 | 업무 데이터와 이벤트 롤백 후 원인 제거·재실행 |
| 다른 연결에서 DB 쓰기 잠금 | DB_BUSY, 잠금 해제 후 재실행 가능 |
| DB 없음 / SQLite가 아닌 파일 | 오류 종료, 빈 DB 생성 및 자동 복구 금지 |
| 로그 초기화 실패 | 태그 처리 시작 전 종료 |
| 시각 이상 이후 재실행 | 저장된 clock_hold 유지, 검토 이벤트만 기록 |
| 시각 이상 해제 | 공통 SYSTEM 감사 로그, 정상 근태 처리 재개 |
| 두 번째 런처 실행 및 강제 종료 | 중복 차단, OS 잠금 해제 후 실행 가능 |
| 수동 TEST 모드 재실행 | REVIEW만 저장, 정상 출퇴근 상태 유지 |
| 읽기 전용 진단 | 무결성/FK/최근 이벤트 및 기록 조회, 변경 없음 |
| 외래 키 위반 테스트 | 진단 오류 코드 1, 자동 수정 안 함 |
| 별도 SQLite 백업 참조 테스트 | 백업 시점 데이터만 복구, 원본 DB 손대지 않음 |
| STEP 14 검증 백업 + 퇴근 COMMIT 직전 종료 | 복구 DB에 OPEN 유지, 진단 후 별도 DB에서 정상 퇴근, 원본 불변 |
| STEP 14 과거 백업 + 퇴근 COMMIT 직후 종료 | 스냅샷에 이후 퇴근 누락, 입력 없는 재실행 시 자동 재생 금지, 기존 DB 덮어쓰기 거부 |

중복 방지 시간이 지난 재태그는 기존 정책상 새로운 태그로 처리된다.
따라서 장애 직후 DB 반영 여부가 불명확한 스캔을 그대로 재입력하는 것은
안전하지 않다. 테스트 test_late_retag_is_not_idempotent_known_limit는 이
한계를 입증하기 위한 테스트이며, "복구 시 재태그 안전"을 인증하는 테스트가 아니다.
자동 복구용 idempotency key 또는 영속 재실행 차단 래치는 구현하지 않았다.
STEP 15는 오류 발생 후 같은 세션의 자동 재시도를 하지 않지만 다음 로그인 때
작업이 다시 실행될 수 있다. 오류를 발견하면 자동 실행을 Disable한 뒤 검토한다.

## 운영 장애 발생 시 절차

### 1. 추가 스캔과 자동 실행 정지

    .\windows\manage_autostart.ps1 -Action Disable

태그 대기 상태일 때 Ctrl+C로 실행 중인 CLI를 정상 종료한다. 처리 도중에
강제 종료하지 않는다. 같은 DB에 접근하는 모든 프로그램을 확인한다.
미확인 장애 중에는 신규 직원 태그, 재태그, 자동 재실행을 하지 않는다.

### 2. 로그 확인

    Get-Content .\logs\attendance.log -Tail 50
    Get-Content .\logs\error.log -Tail 50

- TAG_COMMITTED: 로그 기록 직전 DB COMMIT이 성공했다는 기존 표시.
- commit=UNKNOWN: 저장 여부 불확실. DB를 대조해야 한다.
- commit=YES: 해당 오류는 COMMIT 이후 발생했다는 표시.
- APP_STOP 부재는 비정상 종료 가능성을 알리지만 저장 여부를 판정할 수 없다.
- 로그가 없다고 DB에 이벤트가 없다고 판단하지 않는다. 실제 장애 시 COMMIT
  직후 로그 전에 프로세스가 끝날 수 있다.

### 3. 읽기 전용 DB 진단

STEP 10 테스트 DB 예시:

    python -m scripts.recovery_status --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001

운영에서는 실제 DB/지점/단말 코드로 변경한다. --limit 1~100 지정 가능(기본 20).
전체 DB PRAGMA integrity_check, foreign_key_check, 시간 차단 여부, 장치 상태,
지점별 미종료 세션 수, 해당 단말 최근 이벤트 및 해당 지점 최근 근무 기록을
JSON으로 출력한다. 읽기 전용 SQLite 연결 및 단일 읽기 트랜잭션.
UUID/시간/상태 및 이벤트-근무 기록 참조만 제공하고 RFID UID, 직원 이름/전화,
비밀번호 해시와 사유는 출력하지 않는다. ID 및 근무 시각도 민감하므로 접근 제한.
진단 자체가 모든 이벤트의 누락 여부, 실제 근무 사실 또는 재실행 안전성을
보장하지 않는다. 최근 이벤트는 tagged_at 기준 정렬이며 실제 입력 순서와
다를 수 있다(SUSPECT 시각 포함). 근무 기록은 updated_at 기준 정렬이다.
같은 타임스탬프에서 UUID 역순은 실제 발생 순서를 보장하지 않는다.
최근 이벤트는 단말, 최근 근무 기록은 지점 범위이므로 구분한다.
읽기 전용이라고 SQLite WAL/SHM 보조 파일의 물리 상태까지 불변인 것은 아니다.

종료 코드:
- 0: 무결성/FK 검사 성공, 단말 활성·지원 시각 설정·시간 차단 없음.
- 1: 무결성 검사 실패 또는 FK 위반.
- 2: DB 접근/비정상 형식/스키마/지점/단말/인자 오류.
- 3: 무결성/FK는 정상이나 시간 차단, 단말 비활성 또는 지원하지 않는 시간대.
모든 경우 자동 재시작 허가는 하지 않는다(restart_authorized=false는 정상 검사
결과에서도 유지). 실제 직원의 태그 사실과 최근 이벤트/근무 기록 및 로그를
대조하고 운영자가 복구를 판단한다.

### 4. 장애별 처리

- DB_BUSY: 해당 DB에 접근하는 중복 프로그램을 종료하고 잠금 해제를 확인한다.
  잠금 표시 파일을 수동 삭제하지 않는다.
- DB_CORRUPT / DB_NOT_FOUND / DB_STORAGE: 추가 쓰기를 중단한다. 원본, WAL/SHM
  보조 파일과 관련 로그를 보존한다. 실행 중 DB 파일만 복사하거나 WAL/SHM을
  수동 삭제하거나 손상 DB에 새 스키마를 실행하지 않는다.
  검증된 백업이 있으면 별도 복구 파일에 먼저 검증하고 원본과 대조한다.
  백업 이후의 출퇴근 기록은 자동으로 복원되지 않는다. 데이터 누락을 확인하고
  승인된 업무 절차에 따라 조정한다. STEP 14의 scripts.db_backup verify/restore를 사용하여 검증된 새 DB로 복구한다.
  이번 ZIP은 그 복구 도구 자체를 변경하지 않는다.
- CLOCK_HOLD: 실제 시스템 시각을 확인·정정하고, SUSPECT 이벤트를 검토한 후
  STEP 13의 release_clock_hold 명령을 사용한다. 시각을 임의로 변경하여
  중복 방지나 예외 정책을 회피하지 않는다. 테스트 DB 예시:

    python -m scripts.release_clock_hold --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --reason "시각 및 의심 기록 검토 완료" --confirm-checked

- 출력 오류/비프음 오류: DB가 저장되어 있는지 먼저 확인하고 장치 상태를 점검한다.
- DB 검사 성공이나 commit=UNKNOWN: 최근 이벤트 ID 및 근무 기록을 대조한다.
  단지 로그가 없거나 비프음이 없었다는 이유로 재태그하지 않는다.

### 5. 정상 재실행

운영자가 실제 DB 상태를 확인하고 복구 여부를 판단한 뒤:

    .\windows\manage_autostart.ps1 -Action Enable
    .\windows\manage_autostart.ps1 -Action Start -ConfirmReady

기존 작업이 중복 실행되지 않는지 확인하고 화면/포커스/태그 대기 상태 확인.
일반적인 수동 실행은 STEP 15 런처를 사용한다. attendance_cli.py 직접 실행은
런처 잠금 검사를 우회할 수 있다.

## Windows 실기 검증 체크리스트 (격리 테스트 DB에서만)

1. 실제 Windows 11 / Python 확인 및 위 신규 테스트와 전체 테스트 실행.
2. STEP 15 작업 등록의 TEST 모드로 자동 실행, 로그아웃/로그인 후 화면 확인.
3. 격리 테스트 DB의 HID 모드에서 카드 A 출근 → 태그 대기 상태 Ctrl+C →
   재실행 → 중복 방지 구간 이후 예정된 퇴근 태그. 동일 레코드 완료 확인.
4. 카드 입력 후 비프음 및 화면 결과, 로그와 DB 대조.
5. 실제 Windows에서 동시 런처 차단 및 정상 종료 후 재실행 확인.
6. 위 읽기 전용 진단 명령으로 integrity_check=ok, FK 위반 0건 확인.

실물 카드나 전원 장애 시험은 운영 DB에서 수행하지 않는다. 자동화 테스트가
재현한 COMMIT 경계 및 손상 시험을 위해 실제 단말의 전원을 강제로 차단할
필요가 없다. 현재 키보드형 RFID는 사용자 로그인 및 CLI 포커스가 요구된다.
