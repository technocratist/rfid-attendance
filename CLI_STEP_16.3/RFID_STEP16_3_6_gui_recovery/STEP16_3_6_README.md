# STEP 16.3.6 — 직원용 GUI 중복 실행 방지 및 장애 복구

## 1. 적용 방법

STEP 16.3.5까지 반영한 프로젝트를 기준으로 작성한 변경 파일 ZIP입니다.
1. 직원용 GUI와 CLI (EXE 포함)를 정상 종료합니다. 이전에 설정한 CLI 자동실행 작업도 이중 실행을 피하기 위해 GUI 시험 동안 중지하십시오.
2. 프로젝트 루트에 ZIP을 풀어 동일 경로의 파일을 덮어씁니다.
3. 기존 `attendance.db`, `cli_config.json`, 기존 로그·백업은 그대로 사용합니다.
4. 테스트 DB 복사본으로 먼저 검증합니다. 운영 DB에서 강제 종료 시험을 하지 마십시오.

DB 스키마 변경 없음. 신규 테이블/컬럼/마이그레이션 없음. 출퇴근 Service, Repository, 기존 HID Windows NumLock 수정, 버튼 UI, 비프음, 자동 백업 설정 유지. 추가 패키지 없음.

기존 STEP16.3.5 문서에는 직접 CLI 실행이 잠금을 우회한다고 기재되어 있었으나,
이번 단계에서 `python attendance_cli.py` / `python -m attendance_cli`도 공통 잠금과 복구 저널을 사용하는 공식 실행 경로로 변경했습니다.
내부 함수 `attendance_cli.main(...)`, Service 직접 호출은 저수준 API이며, 임의 외부 스크립트에서 운영 DB에 직접 실행하지 마십시오.
기존 STEP16.2의 cli.exe도 같은 잠금/저널 이름을 사용합니다. 잠금이 없는 그 이전 구버전 또는 수정 전 직접 CLI 프로세스는 반드시 종료하십시오.

## 2. 실행

```powershell
python attendance_gui.py --config .\cli_config.json
```

기존 설정 파일은 수정할 필요 없습니다. mode=HID일 때 실제 출퇴근 기록을 남기며, mode=TEST는 검토 이벤트만 저장합니다.
`--no-sound`, `--no-auto-backup`, `--preview`, `--diagnose-hid` 동작을 유지합니다.
preview와 diagnose-hid는 DB 미연동이며 감시 프로세스를 거치지 않습니다.

기존 설정의 재실행 옵션을 그대로 공유합니다.

| 키 | 기본값 | 의미 |
|---|---:|---|
| restart_limit | 3 | 최초 실행 이후 추가 재시도 최대 횟수 (0~10) |
| restart_delay_seconds | 5 | 비정상 종료 후 재시도 대기 초 (1~300) |

## 3. 실행 구조 및 잠금

```text
attendance_gui.py (Supervisor)
  ├─ .runtime/attendance.lock 보유 (시작~재실행~최종 종료)
  ├─ logs/.supervisor.lock 보유 (기존 CLI Supervisor와 공유)
  ├─ logs/gui_supervisor.log (로테이션)
  └─ attendance_gui.py --worker ... (Worker, 내부 옵션)
       ├─ <DB파일명>.rfid-launcher.lock 보유
       ├─ <DB파일명>.rfid-cli-recovery.json
       ├─ Tkinter 화면 + 버튼 상태
       ├─ 기존 HID / AttendanceController
       └─ 단일 SQLite 실행 스레드 + 기존 AttendanceService
```

두 Python 프로세스가 표시되는 것은 정상입니다. 실제 GUI 창, RFID 수신 및 DB 기록은 Worker 하나만 수행합니다.
DB 정규화된 절대 경로 기준으로 STEP15 런처, STEP16.2 CLI, CLI 직접 실행과 잠금을 공유합니다.
서로 다른 프로젝트 폴더라도 같은 DB를 사용하는 경우 한쪽만 실행됩니다.
감시자가 죽어도 Worker가 살아 있다면 DB 잠금은 유지됩니다.
파일의 존재 여부로 잠금 판단하지 않습니다. OS 파일 잠금이 프로세스 종료 시 해제되므로
잠금 파일은 정상 종료 후에도 남을 수 있습니다. 실행 중 삭제하면 안 됩니다.
같은 DB를 하드링크/별도 파일 복제/네트워크 공유 등으로 운용하는 것은 지원하지 않습니다.
DB 잠금은 협조적 애플리케이션 실행 잠금이며 임의의 외부 DB 편집기를 차단하는 보안 제어가 아닙니다.

## 4. 종료/재실행 정책

| 상황 | 동작 |
|---|---|
| 정상 X 종료 | 백업/DB/로그 정리 후 Worker 0; Supervisor 종료 |
| 처리 중 X 종료 | 처리 완료 후 종료하도록 안내; 활성 작업을 강제 취소하지 않음 |
| Ctrl+C | 새 태그 차단 후 작업 종료 대기; 정상 처리 완료 시 130 |
| 같은 DB CLI/GUI 실행 중 | 4, 신규 실행 차단, 재실행하지 않음 |
| 태그 대기 중 Worker 강제 종료 | 잠금 자동 해제, 동일 설정으로 재실행; DB 무결성/시각 재검사 |
| 태그 처리 중 Worker 강제 종료 | IN_FLIGHT 보존, 20, 자동 재태그/자동 재실행 금지 |
| 처리 결과 표시/저장 성공 여부 미확정 | 입력 차단, 관리자 확인 필요 |
| 설정/DB/로그 시작 오류 | 11, 무한 재실행 없음 |
| 정상적으로 처리된 내부 오류 | 10, 로그 확인 후 수동 재실행 |
| 재시도 제한 초과 | 10, 로그 확인 후 수동 재실행 |

재실행마다 새로운 SelectionState 및 HID 프레임 버퍼가 생성됩니다. 출근/퇴근 버튼은 미선택
(IDLE) 상태이며, 이전 카드 UID, 선택, 대기 입력, 처리 요청을 복원하지 않습니다.
CLI의 AUTO 토글 정책과 GUI의 CHECK_IN/CHECK_OUT 명시적 처리 방식은 유지합니다.

재실행은 Supervisor가 살아 있는 동안에만 가능합니다.
감시자까지 강제 종료하거나 PC 전체가 종료되면 사용자가 다시 실행해야 합니다.
Windows 시작 프로그램/작업 스케줄러에서 직원용 GUI를 실행하도록 변경 및 GUI EXE 패키징은 후속 단계에서 진행합니다.

## 5. 공통 복구 저널

기존 STEP16.2에서 사용하던 DB 옆 `attendance.db.rfid-cli-recovery.json`을 공유합니다.
별도의 GUI용 저널을 만들지 않습니다.

| 상태 | 의미 |
|---|---|
| BOOTING | 시작 중 또는 시작 실패 |
| IDLE | 입력 대기 (이전 결과 표시/확인 완료) |
| IN_FLIGHT | 처리 시작 전 저장; 처리 결과 확인 완료 전까지 유지 |
| CLEAN | 미확정 처리 없이 정상 종료 |

GUI는 RFID 프레임 및 출퇴근 버튼 선택 검증 후, SQLite 실행 스레드로 넘기기 전에 저널을
IN_FLIGHT로 먼저 기록합니다. 작업이 시작되지 못한 경우에도 보수적으로 해당 상태를 유지합니다.
Service가 실제 SQLite 트랜잭션을 처리합니다. 커밋 전 종료는 SQLite가 미커밋 변경을 롤백합니다.
커밋 후 종료는 DB에 이미 저장된 기록을 유지합니다. 화면 출력/결과 확인이 완료된 후에만 IDLE로 전환합니다.
미확정 저널에는 카드 UID/직원 이름을 저장하지 않습니다.

IN_FLIGHT를 DB의 실제 커밋 여부와 동일시하면 안 됩니다. 이미 저장됐을 수도, 롤백됐을 수도 있습니다.
자동으로 태그를 다시 처리하면 안 됩니다. 복구 검사 성공도 해당 근태 기록의 정당성을 보장하지 않습니다.

## 6. 관리자 복구 절차 (IN_FLIGHT)

1. CLI와 GUI를 모두 종료합니다.
2. 아래 읽기 전용 진단을 실행합니다.

```powershell
python attendance_gui.py --config .\cli_config.json --diagnose
```

확인: integrity_ok=true, foreign_key_violations=0, device_active=true, timezone_supported=true,
clock_hold=false, operator_review_required, packaged_recovery_state 및 최근 이벤트/근태 레코드.
IN_FLIGHT인 경우 정상 무결성이어도 종료코드 20입니다. 진단만으로 복구 저널을 변경하지 않습니다.

3. logs/attendance.log, logs/error.log, logs/gui_supervisor.log 및 최근 출퇴근 기록을 대조합니다.
   DB의 실제 기록과 직원의 근무 사실을 관리자가 확인하고, 누락/오류가 있을 경우 별도 근태 정정 절차를 따릅니다.
   시각 보류 및 DB 손상 등이 있는 경우 기존 STEP11/14/16 절차를 먼저 수행합니다.
4. 관리자가 확인을 완료한 뒤에만, 다음 명령으로 다시 실행합니다.

```powershell
python attendance_gui.py --config .\cli_config.json --ack-recovery
```

무결성, 외래키 및 단말/시각 진단이 통과해야 다시 입력이 가능해집니다.
확인 플래그는 최초 Worker 시작에만 전달되며 다음 자동 재시도에 자동 전달되지 않습니다.
이 옵션은 관리자 인증 기능이 아니므로 직원 단축키에 넣지 마십시오. 운영 권한 관리/직원 접근 통제는 별도 과제입니다.
복구 저널을 직접 삭제하거나 수정하여 차단을 해제하지 마십시오.
기존 cli.exe / cli_entry.py의 --ack-recovery도 같은 DB 저널에 대응합니다.

## 7. 테스트 실행

```powershell
python -m unittest discover -s tests -p "test_employee_recovery.py" -v
python -m unittest discover -s tests -p "test_employee*.py" -v
python -m unittest discover -s tests -v
```

테스트는 임시 SQLite DB/합성 데이터를 사용합니다. Linux에서 프로세스 강제 종료/재실행,
실제 SQLite rollback/commit 보존, 잠금, 버튼 상태 초기화를 검증했습니다.
실제 Windows Tkinter 창/USB HID/Windows 파일 잠금은 이 환경에서 직접 확인하지 못했습니다.
기존 실제 화면 테스트는 그래픽 디스플레이가 없을 때 skip됩니다.

### Windows 수동 검증 체크리스트 (격리 테스트 DB)

1. GUI를 하나 실행 후 동일 명령을 두 번째 터미널에서 실행 → STARTUP_ALREADY_RUNNING, GUI 1개 유지.
2. GUI가 실행 중일 때 기존 cli.exe를 실행 → 차단. 역순도 확인.
3. X로 정상 GUI 종료 → 5초 이상 기다려도 재시작하지 않음.
4. GUI 대기 상태에서 출근 버튼만 선택(태그하지 않음).
5. 별도 PowerShell에서 Worker PID를 확인:

```powershell
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -like '*attendance_gui.py*--worker*' } |
    Select-Object ProcessId, ParentProcessId, CommandLine
```

대상 PID를 직접 확인 후 Worker만 강제 종료합니다. Supervisor/운영 프로그램/다른 Python 프로세스를 종료하지 마십시오.

```powershell
# 테스트 Worker의 숫자 PID로 교체
Stop-Process -Id <WORKER_PID> -Force
```

6. 설정된 재실행 대기 후 GUI가 새 PID로 실행되고 출퇴근 버튼이 미선택인지 확인.
7. 버튼 없이 태그 → "버튼을 눌러주세요." 확인. DB에 새 출퇴근 이벤트 없어야 함.
8. 출근/퇴근 버튼 선택 후 태그 → 각각 정상 저장, 미선택으로 복귀.
9. Ctrl+C → 정상 종료, 재실행 없음. DB 상태 및 파일 로그 확인.

실제 저장 순간의 타이밍은 자동 테스트에서 제어하므로 운영 중 수동 강제 종료할 필요가 없습니다.

## 8. 커밋

```text
feat: add shared attendance locks and employee GUI crash recovery (STEP 16.3.6)
```
