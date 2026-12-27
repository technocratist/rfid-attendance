# STEP 16.3.8 — Windows 직원용 GUI EXE 패키징

기준: STEP 16.3.7 실기기 검증 완료 소스. 기존 AttendanceService, Repository, GUI, CLI, DB 연결/WAL, 스키마 및 복구 정책을 변경하지 않습니다.
이 ZIP은 추가되는 패키징 코드·Windows 스크립트·테스트·문서입니다. 작성 환경은 Linux이므로 Windows PE 파일은 포함하지 않으며, 사용자의 Windows 개발 환경에서 아래 명령으로 실제 EXE를 생성합니다.

## 1. 구성

```text
RFID_Attendance_Agent/
├── attendance_gui.py          # 기존 GUI (변경 없음)
├── attendance_gui_entry.py    # 새 Windows EXE 엔트리
├── attendance_gui.spec        # PyInstaller GUI 빌드 설정
├── cli_config.json            # 기존 운영 설정 (그대로 사용)
├── windows/
│   ├── build_gui.ps1
│   └── manage_gui_exe.ps1
├── tests/
│   └── test_packaged_gui.py
└── gui_dist/                  # Windows 빌드 후 생성
    ├── attendance_gui.exe
    └── _internal/             # Python, Tcl/Tk, SQLite, 스키마 SQL 등
```

one-directory 방식입니다. `attendance_gui.exe`만 따로 복사하면 실행되지 않습니다. `gui_dist` 전체를 유지해야 합니다.
실행 PC에는 별도 Python, 가상환경, pip, PyInstaller가 필요하지 않습니다. 빌드 PC에서만 기존 개발용 Python과 패키지가 필요합니다.
Windows x64 Python으로 만든 빌드는 Windows x64용입니다. 실제 운영 PC의 Windows 버전 및 환경에서 검증해야 하며 모든 Windows 버전/아키텍처의 호환성을 보장하지 않습니다.

## 2. Windows EXE 생성

VS Code의 PowerShell에서 기존 프로젝트 루트에 ZIP 내용을 풀고 실행합니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows\build_gui.ps1 -InstallDependencies
```

- `-ExecutionPolicy Bypass`는 해당 PowerShell 프로세스에만 적용하며 시스템 설정을 영구 변경하지 않습니다.
- 기본 Python: `.venv\Scripts\python.exe` (기존 개발 환경 사용).
- PyInstaller 및 Rich 버전 요구사항 파일은 기존 `requirements-step16.2-build.txt`을 재사용합니다. GUI 패키지에는 CLI/Rich를 제외합니다.
- `attendance_gui.spec`은 `console=False`로 PE GUI 서브시스템 빌드를 지정합니다.
- 스키마 SQL은 내장하되 실제 SQLite DB, 설정, 로그, 백업은 포함하지 않습니다.
- 빌드 스크립트가 PE 서브시스템 번호 2, SQL 리소스, 운영 데이터 미포함, EXE의 실 Tk·SQLite 메모리 DB smoke test를 검사한 후 배포 폴더에 게시합니다.
- 기존 `gui_dist`가 존재하면 덮어쓰지 않습니다. 실행 중인 GUI/자동 시작을 정상 중지하고 기존 빌드 폴더를 옮긴 후 재빌드합니다.
- 실패 시 임시 `.gui-build-...` 폴더를 유지하고 위치를 표시합니다.

완료 시:

```text
gui_dist\attendance_gui.exe
```

기존 CLI 배포물 `cli_dist\cli.exe`와 독립적입니다.

### 2.1 미리보기 (DB 미연결, CLI가 켜져 있어도 사용 가능)

```powershell
Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList '--preview'
```

GUI만 열리고 추가 CMD 창이 발생하지 않는지 확인합니다. 미리보기는 실제 출퇴근 저장을 하지 않습니다. 닫으세요.

### 2.2 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_packaged_gui.py" -v
python -m unittest discover -s tests -v
```

Windows에서 빌드 후 실행하면 실제 PE 헤더, EXE self-test, EXE 읽기 전용 설정/DB 시험도 수행합니다. PowerShell 구문 검사는 실제 작업 등록/삭제를 하지 않습니다.

## 3. EXE 운영 경로

기본 배치:

```text
RFID_Attendance_Agent/
├── gui_dist/attendance_gui.exe
├── gui_dist/_internal/
├── cli_config.json
├── data/attendance.db
├── logs/
└── backups/
```

DB 및 로그/백업은 기존 `cli_config.json`을 그대로 해석합니다. 상대 경로의 기준은 설정 파일이 위치한 디렉터리입니다. 기존 설정의 실제 경로가 위 예시와 다르면 기존 경로를 사용합니다.
`gui_dist` 내부에 운영 설정/DB/로그/백업을 놓을 수 없습니다. `_internal/app/database/schema_v1.sql`은 백업 검증에 사용하는 SQL 리소스이며 DB 파일이 아닙니다.
EXE 기본 설정 경로는 실행 파일의 부모 폴더 위의 `cli_config.json`입니다. 즉 위 배치에서 EXE를 탐색기에서 더블클릭하면 기존 운영 설정을 읽습니다.

**실운영 CLI/GUI 및 양쪽 감독 프로세스를 정상 종료하기 전에는 기본 EXE를 실행하거나 설정을 전환하지 않습니다.** 이미 실행 중이면 기존 잠금이 중복 실행을 차단합니다.

## 4. 실기기 EXE 및 재실행 테스트 (반드시 독립 시험 DB)

실제 Windows에서만 수행합니다. 운영 DB로 장애를 유도하지 마세요.

1. STEP16.3.7 방식으로 새 시험 환경을 만듭니다. 예시 UID 대신 실제 카드 2장의 UID를 입력합니다.
```powershell
python -m scripts.employee_gui_hardware_test prepare --registered "0001234567" --unregistered "0007654321"
```
2. `RUN_DIR=` 다음에 출력된 실제 경로로 아래 변수에 직접 할당합니다. Enter만 누르는 Read-Host 방식이 아닙니다.
```powershell
$run = "E:\dev_python_projects\A. RFID_Attendance_Agent\data\employee_gui_hardware_tests\실제_12자리_ID"
Test-Path "$run\normal\cli_config.json"
```
`True`가 나온 뒤 진행합니다.

3. 실제 EXE를 별도 시험 설정으로 실행합니다. 경로의 공백을 보존해야 하므로 ArgumentList에 전체 --config 인수를 따옴표로 감쌉니다.
```powershell
$exe = (Resolve-Path ".\gui_dist\attendance_gui.exe").Path
$config = (Resolve-Path "$run\normal\cli_config.json").Path
Start-Process -FilePath $exe -ArgumentList ('"--config=' + $config + '"'), '--no-auto-backup'
```
STEP16.3.7 정상 8개 시나리오를 같은 세션에서 진행 후 X로 정상 종료하고 검증합니다.
```powershell
python -m scripts.employee_gui_hardware_test verify --run-dir "$run" --scenario normal
```
정상 GUI 1개, 실제 RFID 처리, 버튼 상태, 색상/소리, DB 및 로그 정상. 백업은 이 시험에서는 의도적으로 비활성화합니다. 아래 재실행 시험으로 넘어가기 전 GUI를 닫습니다.

### 4.1 중복 실행

같은 설정으로 EXE 두 번째 호출 시 중복 실행 메시지가 보여야 하고 GUI는 하나만 동작합니다. CLI도 같은 시험 설정으로 실행하면 종료 코드 4입니다. 기존 CLI/GUI 잠금 및 저널 구현은 변경하지 않았습니다.
EXE의 supervisor와 worker 때문에 작업 관리자에는 **같은 이름의 두 프로세스**가 나타날 수 있습니다. 실제 출퇴근 창은 하나이고, DB 연결을 소유하는 것은 worker입니다.

### 4.2 비정상 종료 자동 재실행

STEP16.3.7 fixture는 재실행 한도가 0이므로 재실행 시험용 별도 설정을 만듭니다. 독립 시험의 `locks` DB를 이용하고 원본 설정은 변경하지 않습니다.

```powershell
$restartConfig = "$run\locks\gui_restart_config.json"
$settings = Get-Content -LiteralPath "$run\locks\cli_config.json" -Raw | ConvertFrom-Json
$settings.restart_limit = 2
$settings.restart_delay_seconds = 2
$settings | ConvertTo-Json | Set-Content -LiteralPath $restartConfig -Encoding UTF8

Start-Process -FilePath $exe -ArgumentList ('"--config=' + $restartConfig + '"'), '--no-auto-backup'
```

- GUI의 DB 연결 정상 및 RFID 입력 대기 확인.
- **카드는 태그하지 말고** 출근 버튼을 눌러 선택 상태로 둡니다.
- 별도 터미널에서 같은 `$run` 값으로 supervisor 로그 확인:
```powershell
Get-Content -LiteralPath "$run\locks\logs\gui_supervisor.log" -Tail 12
```
- 최신 `GUI_WORKER_PID pid=...`에 있는 PID가 시험 worker인지 확인합니다. 작업 관리자 세부 정보 탭에서 **그 PID만** 종료합니다. 운영 GUI/CLI, 감독 프로세스, DB 처리 중인 프로세스를 종료하면 안 됩니다.
- 2초 후 새로운 GUI 창이 나타나고 출근/퇴근 버튼이 선택되지 않은 상태인지 확인합니다. 로그에 GUI_WORKER_CRASH_RESTART, 새 GUI_WORKER_PID가 기록됩니다.
- 새 GUI를 X로 닫으면 감독 프로세스도 정상 종료하며 자동 재실행하지 않아야 합니다.
- 동일 시험 설정으로 다시 실행 가능해야 합니다.
- 처리 중 장애의 IN_FLIGHT 복구 정책은 STEP16.3.6 회귀 테스트에서 검증합니다. EXE가 불명확한 저장 결과를 발견하면 재태그하지 말고 관리자 검토 메시지를 표시합니다. 시험을 위해 저널/WAL 파일을 삭제하지 않습니다.

## 5. 바탕화면 바로가기 및 기존 CLI 자동 실행 → GUI 전환

이 단계는 기존 운영 설정(`cli_config.json`)으로 설치합니다. 앞선 시험을 마친 후 테스트 GUI를 모두 닫으세요.
관리 스크립트는 기존 STEP15/STEP16.2와 동일한 현재 사용자 SID 기반 예약 작업 하나만 사용합니다. 새로운 두 번째 작업을 만들지 않습니다. 실제 실행용 설정의 DB/지점/단말/모드를 사전에 검토합니다. 전환 전 백업이 준비되어 있는지 확인하세요.

### 5.1 현 상태 확인

```powershell
.\windows\manage_gui_exe.ps1 -Action Status
```

PowerShell 실행 정책 오류가 발생하면 각 명령을 `powershell -NoProfile -ExecutionPolicy Bypass -File .\windows\manage_gui_exe.ps1 -Action ...` 형태로 실행하세요.

### 5.2 기존 CLI 예약 작업이 있는 경우 (STEP15 또는 STEP16.2)

```powershell
.\windows\manage_gui_exe.ps1 -Action DisableLegacy
```

자동 시작만 비활성화합니다. **기존 CLI가 카드 입력 대기 중인지 확인한 후 Ctrl+C로 정상 종료하고 CMD 및 감독 프로세스가 모두 종료되었는지 확인**합니다. 자동 시작을 비활성화하는 것이 이미 실행 중인 프로그램을 종료하는 것은 아닙니다.

```powershell
.\windows\manage_gui_exe.ps1 -Action Switch -ConfirmReady
```

- STEP16.2는 기존 프로젝트의 기본 CLI EXE 및 동일 config 경로를 확인합니다.
- STEP15는 기존 프로젝트와 이전 작업의 DB/지점/단말/모드가 현재 config와 일치하는지 확인합니다.
- 대기 중이거나 실행 중인 작업, 다른 프로젝트 작업, 설정 불일치 작업은 자동 전환하지 않습니다. 기존 Python/CLI 관리자에서 직접 확인 후 비활성화·정상 종료·제거하고 5.3을 사용합니다.
- EXE 읽기 전용 preflight 성공 및 공유 잠금 확인 후, 기존의 비활성화된 예약 작업 XML을 `.runtime/task-backups/`에 저장합니다. 그 후 검증된 동일 작업 이름의 action/trigger 등을 GUI로 재등록합니다.
- 전환 실패 시 출력된 XML 및 기존 CLI 파일은 보존됩니다. 수동으로 Task Scheduler에서 확인 후 복구할 수 있습니다. 새로운 자동 실행 전환에 사용할 EXE/config가 변경되었다면 임의로 -Force하지 마세요.

### 5.3 예약 작업이 없는 경우

```powershell
.\windows\manage_gui_exe.ps1 -Action Register
```

### 5.4 바로가기 생성 및 즉시 실행

```powershell
.\windows\manage_gui_exe.ps1 -Action Shortcut
.\windows\manage_gui_exe.ps1 -Action Start -ConfirmReady
```

바탕화면에 `RFID Attendance GUI.lnk`가 생성됩니다. 기존 CLI 바로가기는 자동 삭제하지 않으므로, 필요하면 기존 `manage_cli_exe.ps1 -Action RemoveShortcut`로 별도 제거할 수 있습니다. GUI가 실행 중일 때 기존 CLI 바로가기를 실수로 눌러도 동일 DB에는 접근할 수 없습니다.

예약 작업은 **현재 전용 사용자 로그온 시** 실행되고, 비밀번호나 관리자 권한/SYSTEM 계정이 필요하지 않습니다. Windows 로그인 이전 서비스 세션에서는 GUI와 키보드 HID 입력을 사용할 수 없으므로 부팅 트리거 대신 인터랙티브 로그온을 사용합니다.
작업 스케줄러의 무조건 실패 재시작을 설정하지 않습니다. 기존 GUI 감독 프로세스가 제한된 재시작을 관리합니다. 사용자가 X로 정상 종료했을 때는 즉시 자동 재실행되지 않고, 바탕화면 바로가기나 다음 로그온으로 실행합니다.

## 6. 부팅 및 운영 확인

1. GUI 자동 시작 전환 후 위 Start로 정상 실행 확인.
2. GUI를 X로 정상 종료한 뒤 기존 Windows 사용자에서 로그아웃/재로그인 또는 시스템 재부팅 및 로그인.
3. 출퇴근 창만 하나 열림, 추가 CMD 없음, HID 모드 / DB 연결 정상 / 시스템 시각 / 백업 상태 확인.
4. Task Scheduler 상태 확인:
```powershell
.\windows\manage_gui_exe.ps1 -Action Status
```
5. 바탕화면 바로가기를 연속 더블클릭했을 때 중복 실행 차단 여부 확인. 안내 메시지는 닫아야 해당 실패 실행이 완료됩니다.
6. 정상 종료 후 바로가기 재실행 확인. Python/가상환경이 없는 Windows 대상 PC에서는 전체 `gui_dist`와 적절한 외부 설정·DB(운영 DB는 안전한 정상 백업을 이용)를 배치하여 미리보기 및 시험용 설정에서 확인합니다. Python 제거를 통한 실험은 불필요합니다.

운영 환경에서 장애 발생 시 `logs/attendance.log`, `logs/error.log`, `logs/gui_supervisor.log` 경로는 기존 config에 따른 외부 로그 폴더입니다.
EXE는 콘솔 출력이 없으므로 정상 종료에는 메시지 표시가 없고, 중복·시작 실패·복구 필요·재실행 한도 초과에는 native Windows 안내창을 표시합니다. Worker는 안내창을 중복 표시하지 않습니다.
읽기 전용 진단(실행 중인 CLI/GUI 종료 후):
```powershell
Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList '--diagnose'
```
복구 승인 `--ack-recovery`는 실제 DB 및 로그, 근무 기록을 관리자가 검토한 후에만 사용합니다. 실행 스케줄/바로가기에는 해당 옵션을 넣지 않습니다.

## 7. 운영 관리 명령어

```powershell
.\windows\manage_gui_exe.ps1 -Action Status
.\windows\manage_gui_exe.ps1 -Action Disable
.\windows\manage_gui_exe.ps1 -Action Enable
.\windows\manage_gui_exe.ps1 -Action Start -ConfirmReady
.\windows\manage_gui_exe.ps1 -Action RemoveShortcut
```

예약 작업 제거는 Disable 및 정상 종료 확인 후:
```powershell
.\windows\manage_gui_exe.ps1 -Action Remove -ConfirmReady
```
Remove는 실행 파일, DB, 백업, 로그를 삭제하지 않습니다. preflight가 실패하면 삭제를 보류하고 원인을 확인합니다. GUI→CLI 롤백은 GUI 작업을 비활성화, 정상 종료, 제거 후 보존된 CLI 작업 XML을 작업 스케줄러에서 기존 이름으로 가져오거나 해당 기존 CLI 스크립트로 다시 등록합니다. 동일 사용자, 기존 설정/동일 DB를 확인하고 이전 CLI 작업이 Disabled로 복원되면 직접 Enable합니다.

## 8. Git 관리

기존 .gitignore에 필요하면 다음 빌드 및 시험 경로를 추가(기존 파일을 덮어쓰지 않음):
```gitignore
gui_dist/
.gui-build-*/
.runtime/
data/employee_gui_hardware_tests/
```
기존 업무 DB, 카드 UID가 있는 테스트 DB, 로그, 백업, 작업 XML 등을 Git에 커밋하지 마세요.

추천 커밋:
```text
feat: 직원용 GUI Windows EXE 패키징 및 자동 실행 전환 (STEP 16.3.8)
```
