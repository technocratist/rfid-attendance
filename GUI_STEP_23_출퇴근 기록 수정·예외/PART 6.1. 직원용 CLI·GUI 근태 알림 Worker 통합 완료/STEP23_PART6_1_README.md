# STEP 23 PART 6.1 직원용 프로그램에 근태 알림 검사기 통합

STEP 23 PART 6 적용본 기준 변경 파일입니다. 기존 프로젝트 루트에 폴더 구조를 유지해 덮어씁니다. 이전 PART 6 안내의 별도 검사기 시작 절차는 이 문서로 대체합니다. DB 마이그레이션이나 설정 키 추가는 없습니다.

## 실행 조건과 범위

- SQLite v11과 HID 모드에서 직원용 CLI 또는 GUI 중 하나만 실행합니다. 출퇴근 세션을 연 후 별도 스레드가 즉시 검사하고, 이후 DB에 설정된 검사 주기(기본 30초)를 따릅니다. 자동 백업을 꺼도 검사합니다.
- 직원 프로그램과 같은 DB, 같은 RFID 지점의 모든 대상 직원을 검사합니다. 관리자 GUI를 꺼도 됩니다. 관리 화면만 켠 경우, 직원 프로그램이 시작에 실패한 경우, 절전 및 전원 종료 중에는 내장 검사가 동작하지 않습니다.
- TEST, 미리보기, 진단, 자체 검사, 구버전 DB는 자동 검사에서 제외합니다. GUI의 감독 프로세스는 검사기를 띄우지 않습니다.
- 별도 실행 명령은 유지합니다. 기존에 따로 실행한 검사기는 Ctrl+C로 종료하고, 별도 예약 작업을 등록한 경우 해당 작업만 중지합니다. 같은 DB와 지점 잠금을 다른 검사기가 선점하면 내장 검사기가 5초 간격으로 다시 시도합니다. 남은 잠금 파일을 지우지 마세요.
- 검사마다 독립된 SQLite 연결을 사용합니다. 직원 프로그램이 정상 종료되면 대기를 해제하고 진행 중인 검사가 끝날 때까지 기다립니다. DB 복구·교체 전에는 모든 프로그램을 종료합니다.
- 일시적인 SQLite 오류는 5초 후 재시도합니다. 시각 이상 감지 시 검사를 중단합니다. 시스템 시각 및 기존 시각 보류 상태를 점검한 후 재시작합니다. 검사기 자체 실패는 로그에 남기고 출퇴근 입력은 계속 받습니다.
- 로컬 알림 생성 및 해소 범위입니다. 문자·카카오톡 전송은 포함하지 않습니다.

## 개발 DB 사전 확인

직원용 프로그램을 종료한 상태에서 프로젝트 루트 PowerShell로 실행합니다. 개발 DB와 BR, 등록된 활성 단말기, HID, 스키마 11을 확인합니다. 다른 DB가 나오면 실행 전에 외부 설정을 수정하세요.

```powershell
@'
from contextlib import closing
from app.infrastructure.cli_deployment import load_config
from app.database.connection import get_connection
from scripts.windows_autostart import check_config
c=load_config("cli_config.json")
print(c.db, c.branch, c.device, c.mode, c.logs)
with closing(get_connection(c.db,read_only=True)) as db:
    print("schema",db.execute("PRAGMA user_version").fetchone()[0])
    print([tuple(r) for r in db.execute("SELECT b.branch_code,d.device_code,d.is_active,b.timezone FROM branches b LEFT JOIN devices d ON d.branch_id=b.branch_id")])
print(check_config(c.db,c.branch,c.device))
'@ | python -
python attendance_gui_entry.py --config .\cli_config.json --check
python -m unittest discover -s tests -p "test_embedded_alert_worker.py" -v
```

종료 코드 11이 계속되면 위 검사 결과에서 DB 경로, 스키마, 지점과 단말기 조합, 활성 여부, Asia/Seoul 및 로그 폴더 권한을 확인합니다. 내장 검사기는 출퇴근 세션이 열려야 시작합니다.

## Windows 빌드 및 확인

기존 EXE는 패치를 반영하지 않습니다. 직원용 자동 실행을 잠시 중지하고 관련 프로세스를 종료합니다. 새 배포본을 만들기 전에 기존 배포 폴더를 보관합니다. 아래 두 스크립트는 기본적으로 .venv를 사용합니다. 다른 빌드 환경이라면 -PythonPath로 python.exe 경로를 지정합니다.

```powershell
$stamp = Get-Date -Format yyyyMMdd_HHmmss
foreach ($dir in 'cli_dist','gui_dist') {
    if (Test-Path -LiteralPath $dir) {
        Rename-Item -LiteralPath $dir -NewName "${dir}_$stamp" -ErrorAction Stop
    }
}
.\windows\build_cli.ps1
.\windows\build_gui.ps1
.\cli_dist\cli.exe --config .\cli_config.json --check
$LASTEXITCODE
$p = Start-Process .\gui_dist\attendance_gui.exe -ArgumentList '--config .\cli_config.json --check' -PassThru -Wait
$p.ExitCode
```

두 검사 모두 0을 확인한 뒤 사용할 직원 프로그램 하나를 실행합니다. 기존 자동 실행 작업을 다시 켜는 경우 수동 실행과 중복되지 않도록 합니다. 배포 폴더 전체를 사용합니다.

```powershell
# CLI
.\cli_dist\cli.exe --config .\cli_config.json
# 또는 GUI
Start-Process .\gui_dist\attendance_gui.exe -ArgumentList '--config .\cli_config.json'
```

## 수동 검증

1. 다른 PowerShell에서 아래 관리자 GUI를 실행합니다. 홈이나 근태 알림에서 최근 검사 시각이 한 주기 후 갱신되는지 확인합니다. 직원 태그 없이도 갱신됩니다.
2. 관리자 GUI를 종료하고 두 주기 후 다시 열어 검사 시각을 확인합니다. 개발 DB의 테스트 직원에게 미출근 알림이 있으면 실제 출근을 태그해 다음 검사에서 해소되는지 봅니다.
3. 직원 프로그램을 종료하고 다른 직원 프로그램으로 전환합니다. 기존 미해소 알림의 중복 생성이 없는지 확인합니다.
4. 두 직원 프로그램과 독립 검사기를 모두 종료하면 최근 검사 시각이 더 이상 갱신되지 않습니다. 설정 주기의 두 배에 5초를 더한 시간 이후 홈을 갱신하면 검사 지연이 표시됩니다.

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

설정의 log_dir 아래 attendance.log에서 ALERT_WORKER_ACTIVE(잠금 획득), ALERT_WORKER_STANDBY(잠금 대기), ALERT_WORKER_STOP(종료), ALERT_WORKER_START_FAILED 또는 ALERT_WORKER_FAILED(오류)를 확인합니다. ACTIVE는 검사 성공 자체를 보장하지 않으므로 최근 검사 시각도 확인합니다.

자동 테스트는 임시 SQLite와 모의 입력 기반입니다. Windows EXE 빌드, 실제 창 및 USB HID 장비 검증은 별도입니다.
