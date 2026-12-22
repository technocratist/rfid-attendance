# STEP 16.2 — Windows CLI 실행 파일 패키징

## 목적 및 적용 범위

STEP 16.1(Rich CLI) 프로젝트에 덮어쓰는 증분 패치입니다. STEP 01~16.1
파일과 STEP 14 백업, STEP 15 자동 실행, STEP 16.1 Rich 의존성이 이미
프로젝트에 존재해야 합니다. Service, Repository, DB 스키마 및 출퇴근
판정 정책은 변경하지 않았습니다. 기존 DB를 삭제하거나 초기화하지 마십시오.

이 ZIP은 Windows 빌드용 소스/스크립트입니다. Linux에서 Windows EXE를
생성하지 않았습니다. Windows 개발 PC에서 빌드하고, 생성된 cli_dist 폴더
전체를 배포하십시오. 대상 PC에서는 Python 또는 .venv가 필요 없습니다.
Windows PowerShell 5.1 및 프로젝트의 Windows Python 3.12+를 전제로 합니다.

## 파일 구조

```
project/
  attendance_cli.py              # 기존 CLI, 복구 상태 통지 콜백만 추가
  cli_entry.py                   # EXE 엔트리/감독자/작업 프로세스
  cli.spec                       # PyInstaller onedir 정의
  cli_config.example.json        # 안전한 TEST 설정 예시
  cli_config.json                # 사용자가 만드는 실제 설정 (외부)
  requirements-step16.2-build.txt
  app/infrastructure/
    cli_deployment.py            # 설정/경로/복구 저널
  windows/
    build_cli.ps1
    manage_cli_exe.ps1
  tests/test_packaged_cli.py
  cli_dist/                      # Windows 빌드 후 생성되는 배포 폴더
    cli.exe
    _internal/                   # 실행에 필요한 Python 런타임/라이브러리
  data/
    attendance.db                # 기존 외부 운영 DB
    backups/                     # 외부 백업
  logs/                          # 외부 로그 및 supervisor.log
  .runtime/                      # 기존 STEP 15와 공유하는 실행 잠금
```

## 1. 설치 전 준비

운영 DB를 별도 위치에 먼저 백업합니다(STEP 14 절차). 예약 작업이 실행
중이면 기존 자동 실행을 비활성화한 후 태그 대기 상태에서 Ctrl+C로 정상
종료합니다. 아래 명령은 STEP 15 작업이 등록된 경우에만 실행합니다.
프로그램이 실행 중인 상태에서 DB, WAL, SHM, 실행 잠금 및 복구 파일을
삭제하거나 수정하지 마십시오.

```powershell
.\windows\manage_autostart.ps1 -Action Disable
# 기존 CLI 창의 태그 대기 상태에서 Ctrl+C, 종료 확인
.\windows\manage_autostart.ps1 -Action Remove -ConfirmReady
```

ZIP을 기존 프로젝트 루트에 풀어 파일을 덮어씁니다. 실제 DB는 ZIP에
포함되지 않습니다.

## 2. Windows 개발 PC에서 EXE 빌드

```powershell
.\windows\build_cli.ps1 -InstallDependencies
```

기본 Python 경로는 .venv\Scripts\python.exe입니다. 필요 시
-PythonPath "C:\경로\python.exe"를 지정하십시오.
PyInstaller/Rich를 설치한 뒤 임시 staging 경로에서 onedir 방식으로 빌드,
스키마 리소스 및 DB 미포함 여부 확인, --version, --self-test를 실행하고
모두 성공하면 cli_dist 폴더로 이동합니다. 이미 cli_dist가 있으면
덮어쓰지 않습니다. 업데이트 시 예약 작업을 비활성화하고 모든 프로세스가
종료되었는지 확인한 다음 기존 cli_dist를 별도 보관하고 다시 빌드합니다.
cli.exe만 복사하지 말고 _internal을 포함한 cli_dist 전체를 복사하십시오.

## 3. 외부 설정

```powershell
Copy-Item .\cli_config.example.json .\cli_config.json
notepad .\cli_config.json
```

기존 cli_config.json이 있는 경우 위 Copy-Item을 실행하지 말고 기존
설정을 유지/검토하십시오. 경로는 설정 파일의 위치를 기준으로 해석합니다.
예시는 실제 기록을 변경하지 않는 TEST 모드 및 테스트 DB를 사용합니다.
db_path는 실제 존재하는 DB 파일이어야 하며, branch_code/device_code는
해당 DB의 기존 활성 지점/단말과 일치해야 합니다. 운영 적용 전에
별도 테스트 DB로 확인하고 db_path 및 코드와 mode를 명시적으로
"HID"로 변경하십시오. 테스트/운영 로그와 백업도 서로 분리하십시오.

log_dir, backup_dir은 EXE 폴더 밖에 둡니다. backup_interval_minutes
기본 예시 60, backup_keep 168, restart_limit 3, restart_delay_seconds 5입니다.
설정 파일, DB, 로그, 백업을 모두 cli_dist 외부에 유지해야 합니다.

```powershell
.\cli_dist\cli.exe --self-test
.\cli_dist\cli.exe --check
.\cli_dist\cli.exe
```

--check는 출퇴근을 처리하지 않는 읽기 전용 사전 확인입니다.
--self-test는 외부 DB 없이 내장 의존성 및 스키마를 확인합니다.
기본 설정은 cli_dist 상위 폴더의 cli_config.json입니다.
별도 위치라면 --config "C:\경로\cli_config.json"을 사용합니다.

## 4. 바로가기 및 자동 실행 설정

실제 RFID가 연결된 전용 Windows 사용자로 로그인하여 실행합니다.

```powershell
.\windows\manage_cli_exe.ps1 -Action Shortcut
.\windows\manage_cli_exe.ps1 -Action Register
.\windows\manage_cli_exe.ps1 -Action Start
.\windows\manage_cli_exe.ps1 -Action Status
```

바탕화면에 RFID Attendance.lnk가 생성되며 더블클릭으로 실행합니다.
예약 작업과 바로가기는 같은 EXE/설정을 참조합니다. 예약 작업 등록은
부팅 자체가 아니라 해당 사용자 로그온 시 콘솔을 열도록 설정됩니다.
USB HID 키보드 입력 방식이므로 콘솔에 입력 포커스를 유지해야 합니다.
이전 STEP 15 예약 작업이 남아 있으면 등록을 거부합니다.
대상 PC에서 Python 없이 사용하려면 cli_dist, 실제 cli_config.json,
외부 DB 및 windows/manage_cli_exe.ps1을 동일한 상대 구조로 배치합니다.
-ExePath, -ConfigPath로 별도 절대경로를 지정할 수도 있습니다.

비활성화 및 제거:

```powershell
.\windows\manage_cli_exe.ps1 -Action Disable
# 태그 대기 상태에서 Ctrl+C, 종료 확인
.\windows\manage_cli_exe.ps1 -Action Remove -ConfirmReady
.\windows\manage_cli_exe.ps1 -Action RemoveShortcut
```

## 5. 중복 실행 방지 및 복구

감독자(supervisor)와 실제 출퇴근 worker가 각기 프로세스로 실행됩니다.
정상적인 작업 관리자 표시에서는 cli.exe가 두 개 나타날 수 있으나
실제 출퇴근 처리 worker는 하나만 허용됩니다.
프로젝트 실행 잠금(.runtime/attendance.lock), 로그 폴더 감독자 잠금,
DB별 기존 launcher 잠금을 이용해 바로가기 연타 및 예약 작업과의
중복을 방지합니다. 직접 attendance_cli.py를 실행하면 이 보호를
우회하므로 운영 중에는 EXE와 동시에 실행하지 마십시오.

DB별 복구 저널(.rfid-cli-recovery.json 접미사)은 BOOTING, IDLE,
IN_FLIGHT, CLEAN 상태를 기록합니다. 태그 처리 전에 IN_FLIGHT를
남기고 다음 입력 대기 시 IDLE로 돌아갑니다.

| 상황 | 처리 |
|---|---|
| 정상 Ctrl+C/EOF 종료(태그 대기 중) | 자동 재실행하지 않음, 바로가기 이용 |
| worker 비정상 종료(태그 대기 중) | DB 읽기 전용 복구 점검 이후 제한된 횟수만 재실행 |
| 태그 처리 중 worker 장애 | 재실행 시 RECOVERY_REQUIRED로 입력 차단 |
| 설정 오류/DB 점검 실패/통제된 종료 | 무한 재시작하지 않음 |
| 감독자 포함 전체 콘솔 종료/전원 차단 | 즉시 자동 복구 보장 불가, 바로가기 또는 다음 로그온 |

처리 중 중단된 태그를 자동 재입력하거나 누락/성공으로 간주하지 않습니다.
복구 필요 시 감독자 로그, CLI 시스템 로그, attendance_events 및
attendance_records를 함께 대조합니다. 외부 DB를 변경하는 복구 작업은
기존 STEP 14/16 절차를 따릅니다.

```powershell
.\cli_dist\cli.exe --diagnose
# 실제 기록을 확인하고 중복/누락 처리 여부를 결정한 관리자만 실행
.\cli_dist\cli.exe --ack-recovery
```

--ack-recovery는 관리자가 확인했음을 명시하는 운영 옵션이지 관리자
인증 기능이 아닙니다. 복구 상태 파일을 삭제하여 우회하지 마십시오.
안전상 작업 스케줄러의 RestartCount는 설정하지 않아 감독자/worker를
중복 감독하거나 직원의 정상 종료를 반복 재실행하지 않습니다.
전원 강제 차단 시 저널 기록의 내구성은 파일시스템 및 전원 상태에
의존합니다.

## 6. 테스트

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_packaged_cli.py -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

전체 회귀 테스트: 282개 중 262개 성공, GUI 20개는 화면 없는 Linux
환경에서 건너뜀. STEP 16.2 신규 24개 통과. Linux 가상 터미널에서
worker 강제 종료 후 자동 복구 및 태그 중복 기록 방지를 검증했습니다.
Windows EXE, PowerShell 예약 작업 및 실제 RFID 장치 검증은 미실시입니다.

Windows 테스트 DB에서 아래 항목을 순서대로 점검하십시오.
- EXE --self-test와 --check 성공
- Python/.venv가 없는 별도 Windows PC 또는 테스트 VM에서 실행
- 바로가기로 실행 후 여러 번 더블클릭하여 입력 worker 하나만 존재
- 정상 Ctrl+C 후 자동 재실행하지 않고 바로가기로 재실행 가능
- 테스트 DB에서 HID 카드 태그 및 출퇴근 처리, Rich 색상, 비프음 확인
- 입력 대기 중 감독자가 아닌 worker만 작업 관리자에서 강제 종료:
  재시작/로그 확인, DB에 중복 이벤트가 없어야 함
- 태그 처리 중 장애 복구는 테스트 DB에서만 확인:
  RECOVERY_REQUIRED 및 --diagnose, 확인 뒤 --ack-recovery
- 로그온 시 예약 작업 실행, 콘솔 포커스와 HID 동작 확인
- 외부 DB/백업/로그 유지, EXE 폴더 교체 후 기존 기록 유지 확인

