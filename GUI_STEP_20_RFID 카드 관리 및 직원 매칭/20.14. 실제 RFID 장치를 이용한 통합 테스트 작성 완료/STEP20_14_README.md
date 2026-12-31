# STEP 20.14 — 실제 RFID 장치 통합 테스트

적용 기준: STEP 20.11~20.13까지 적용한 프로젝트, SQLite v8. 이 패치는 검증용
스크립트와 테스트만 추가합니다. 운영 Service/Repository, DB 스키마, PyInstaller 명세,
기존 자동 실행 설정은 변경하지 않습니다. 새 v8 테스트 DB에는 가상 직원과
퇴직자 검사용 합성 카드만 생성합니다. 실제 카드 A~D는 관리자 GUI에서 직접 등록합니다.

## 1. 패치 적용 및 자동 테스트

ZIP 내부 폴더 구조 그대로 기존 프로젝트 루트에 복사합니다. 프로젝트 루트의
PowerShell에서 가상환경을 사용합니다.

```powershell
.\.venv\Scripts\Activate.ps1
python -m unittest discover -s tests -p "test_admin_card_hardware_acceptance.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

자동 테스트는 실제 v8 SQLite와 실제 인증·카드·출퇴근·감사 Service로 25개의
검증 지점을 실행합니다. 키보드 이벤트는 합성 입력입니다. 디스플레이·Windows EXE·
물리 장치 동작은 자동 테스트 통과만으로 합격하지 않습니다.

## 2. 자동 실행 일시 중지 / 기존 실행 종료

운영 중인지 확인하고 업무가 중단되어도 되는 시간에 진행합니다. 현재 예약 작업을
확인합니다. 기존 GUI EXE 자동 실행을 사용한다면 다음을 실행합니다.

```powershell
.\windows\manage_gui_exe.ps1 -Action Status
.\windows\manage_gui_exe.ps1 -Action Disable
```

CLI EXE 자동 실행이면 `.\windows\manage_cli_exe.ps1 -Action Disable`,
STEP 15 소스 자동 실행이면 `.\windows\manage_autostart.ps1 -Action Disable`을
대신 사용합니다. 실제 예약 작업과 설정 경로가 일치해야 합니다. 별도 경로를 쓰는
설치에서는 기존 스크립트의 -ExePath, -ConfigPath 등 해당 인자를 지정합니다.
작업이 없으면 비활성화는 생략합니다. **직원용 GUI를 X로, CLI는 태그 대기 상태에서
Ctrl+C로 정상 종료하고 관리자 GUI도 닫습니다.** 예약 작업 비활성화만으로 실행 중
프로세스가 종료되지는 않습니다. 강제 종료하거나 DB의 -wal/-shm 파일을 삭제하지 마십시오.

## 3. 독립적인 하드웨어 테스트 DB 준비

실제 서로 다른 RFID 카드 4장을 확보하고 A/B/C/D라고 구분합니다. A는 선행 0이
포함된 카드여야 합니다. 메모장을 열어 한 장씩 태그하여 UID를 확인한 뒤 메모장을
닫습니다. UID는 숫자가 아닌 문자열로 취급합니다. 아래 명령에서 Read-Host에
실제 UID를 입력합니다(예시 UID를 그대로 사용하지 마십시오).

```powershell
$a = Read-Host "카드 A UID (선행 0 포함)"
$b = Read-Host "카드 B UID"
$c = Read-Host "카드 C UID"
$d = Read-Host "카드 D UID"
$run = python -m scripts.card_hardware_integration_test prepare --a "$a" --b "$b" --c "$c" --d "$d"
if ($LASTEXITCODE -ne 0 -or -not $run) { throw "테스트 DB 준비 실패" }
$run
$cfg = Join-Path $run "cli_config.json"
Test-Path -LiteralPath $cfg -PathType Leaf
Get-Content -LiteralPath $cfg
```

**$run은 prepare 명령이 출력한 절대 경로를 바로 대입한 변수입니다.**
PowerShell을 다시 열면 실제 출력 경로를 아래처럼 직접 대입하고 $cfg를 다시 생성합니다.
`Read-Host "경로"`는 해당 경로를 변수에 넣는 명령이 아닙니다.

```powershell
# 생성된 실제 절대 경로로 바꿀 것
$run = "E:\dev_python_projects\A. RFID_Attendance_Agent\data\card_hardware_tests\<실제 생성 ID>"
$cfg = Join-Path $run "cli_config.json"
```

생성 구조:

```text
data/card_hardware_tests/<12자리 실행 ID>/
  attendance_hw.db
  cli_config.json
  manifest.json
  checkpoints.json     # 첫 --confirm 후 생성
  logs/                # 앱 실행 후
  backups/             # 백업 실행 후
```

- DB 스키마 v8, 독립 지점 HW20-<ID>, 단말기 HW-DEV, HID 모드.
- 직원 코드 HW-A, HW-B, HW-C, HW-D는 재직 중인 가상 직원, HW-R은 퇴직 직원.
- HW-X는 퇴직 직원 할당 거절 테스트용 합성 미할당 카드입니다. 실물 카드가 아닙니다.
- A~D는 **아직 미등록**입니다. 최초 관리자도 존재하지 않습니다.
- 기존 data/attendance.db, attendance_dev_test.db, attendance_test_v4.db,
  cli_config.json 등은 수정하지 않습니다.
- DB에는 실제 태그 UID가 저장됩니다. manifest에는 무작위 salt를 붙인 UID 해시,
  checkpoint에는 별칭/업무 상태/행 해시 및 식별자만 보관합니다. 해시는 UID를
  완전히 익명화하지 않습니다. 전체 테스트 폴더 및 터미널 기록을 비공개로 관리하십시오.
- 확인 스크립트는 지정된 테스트 루트 내부의 prepare 생성 폴더와 일치하는 설정,
  DB 지점·단말기·직원 식별 정보만 허용합니다. 기존 DB 경로 인자를 받지 않습니다.
- 테스트 중 실사용 카드가 다른 파일에 입력되지 않도록 실제 직원의 카드 사용을
  중단하고, 반드시 독립 설정을 지정하십시오.

## 4. 새 CLI/GUI EXE 빌드 및 v8 사전 검사

STEP 20 이전 빌드는 v8 카드 상태/스키마 검증 구현이 포함되지 않을 수 있으므로
동일 소스에서 모두 다시 빌드합니다. 기존 배포 디렉터리를 덮어쓰지 않습니다.
예약 작업을 비활성화하고 모든 앱이 종료된 것을 다시 확인합니다.

```powershell
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if (Test-Path -LiteralPath .\cli_dist) { Rename-Item -LiteralPath .\cli_dist -NewName "cli_dist_old_$stamp" }
if (Test-Path -LiteralPath .\gui_dist) { Rename-Item -LiteralPath .\gui_dist -NewName "gui_dist_old_$stamp" }
.\windows\build_cli.ps1
.\windows\build_gui.ps1
```

빌드 의존성 설치가 필요할 때만 각 스크립트에 -InstallDependencies 옵션을 지정합니다.
빌드 결과는 cli_dist/cli.exe, gui_dist/attendance_gui.exe와 각 _internal 디렉터리입니다.
EXE만 복사하지 않고 전체 디렉터리 단위로 보존·배포합니다.

```powershell
.\cli_dist\cli.exe --config "$cfg" --check
if ($LASTEXITCODE -ne 0) { throw "CLI v8 사전 검사 실패" }
$p = Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList ('--config="{0}" --check' -f $cfg) -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "GUI v8 사전 검사 실패: $($p.ExitCode)" }
```

기존 빌드의 자체 --self-test가 아니라 실제 외부 v8 테스트 DB에 대한 --check입니다.
둘 다 성공한 후 실제 테스트를 진행합니다.

## 5. 관리자 및 직원 프로그램 실행

관리자 GUI:
```powershell
python admin_gui.py --config "$cfg"
```
별도 PowerShell에서 실행하면 검증 명령을 계속 사용할 수 있습니다. 최초 관리자
가입 화면에서 테스트 전용 계정을 생성하고 로그인합니다(운영 계정 정보 재사용 금지).
RFID 카드 관리 메뉴에서 작업합니다. 설정을 확인하지 않고 운영용 기본 DB를 열지 마십시오.

직원용 GUI (새 EXE):
```powershell
Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList ('--config="{0}"' -f $cfg)
```

직원용 CLI (새 EXE, 별도 창/터미널):
```powershell
.\cli_dist\cli.exe --config "$cfg"
```

필요 시 원인 분리를 위한 소스 실행:
```powershell
python attendance_gui.py --config "$cfg"
python cli_entry.py --config "$cfg"
```

CLI와 직원용 GUI는 동시에 실행하지 않습니다. 카드를 새로 등록할 때는 직원용
CLI/GUI를 모두 정상 종료하십시오. 관리자 일반 조회/할당/회수/상태 관리와
직원용 프로그램의 동시 사용은 가능하지만 태그할 때는 올바른 창에 포커스를 둡니다.
실제 리더기가 USB HID 키보드처럼 동작하므로, 출퇴근 입력에서만 직원용 GUI
출근/퇴근 버튼을 누른 직후 태그하십시오. CLI는 AUTO 모드입니다.
모든 연속 정상 태그는 3초 중복 판정 창과 시간 경계 오차를 피하도록 4초 이상
간격을 두십시오. 테스트 도중 시스템 시간 변경 금지.

## 6. 순차 검증 방법

각 번호의 화면 결과를 직접 확인한 다음 아래를 실행합니다. 예를 들어 1번:
```powershell
python -m scripts.card_hardware_integration_test verify --run-dir "$run" --step 1 --confirm
```
반복 입력을 줄이려면 PowerShell의 검증 함수를 정의합니다.
```powershell
function Confirm-Step20([int]$n) {
    python -m scripts.card_hardware_integration_test verify --run-dir "$run" --step $n --confirm
    if ($LASTEXITCODE -ne 0) { throw "STEP $n 검증 실패. 다음 단계로 진행하지 마십시오." }
}
# 예: 1번 수행 직후
Confirm-Step20 1
```

--confirm 없이 실행하면 DB 증거만 확인하고 단계가 진행되지 않습니다.
--confirm은 실제 화면/비프음/물리 입력 결과까지 확인했다는 운영자 확인 기록입니다.
스크립트가 하드웨어를 직접 검사했다는 뜻은 아닙니다. 모든 검증은 지정된 단계
직후 수행하고, 초과 태그·다른 카드 등록·별도 카드 변경을 하지 마십시오.
예상하지 않은 변경이 있으면 실패 정보를 보존하고 새 prepare로 처음부터 진행합니다.
checkpoint를 삭제하거나 DB 행을 수동 수정하여 합격시키지 마십시오.

| 번호 | 실행 절차 (각 행 완료 후 Confirm-Step20 번호) | 기대 결과 |
|---|---|---|
| 01 | 직원 앱 종료 상태. 관리자 RFID 카드 관리 → 카드 신규 등록 → 실제 A 태그, 관리 번호 HW-A, 사용 가능으로 저장 | A 등록 및 생성 감사 로그 |
| 02 | 01에서 UID 입력창이 실제 UID와 동일했는지 확인. 저장된 UID는 스크립트가 제공된 해시와 비교 | 선행 0 보존 |
| 03 | 동일 A를 신규 등록하여 관리 번호 HW-DUP으로 저장 시도. 차단 확인 후 취소 | 중복 UID 거절, DB 변화 없음 |
| 04 | 실제 B를 HW-B로 신규 등록(미할당 유지). HW-A 선택 → 할당 → HW-A 직원 선택 | A→직원 A, 담당자/시각 기록 |
| 05 | GUI EXE 실행 → 출근 버튼 → A 태그 | 직원 A 출근 완료, OPEN |
| 06 | 4초 이상 대기 → 퇴근 버튼 → A 태그 | 직원 A 퇴근 완료, COMPLETED |
| 07 | 출근 버튼 → 아직 등록하지 않은 C 태그 | UNREGISTERED / CARD_NOT_FOUND, 성공 기록 없음 |
| 08 | 출근 버튼 → B 태그(카드는 등록됐지만 미할당) | INACTIVE / CARD_UNASSIGNED |
| 09 | 관리자에서 이미 할당된 A의 일반 할당으로 직원 B에게 추가 할당 시도(버튼 비활성도 정상) | 동일 카드 중복 할당 차단 |
| 10 | 미할당 B의 할당 화면에서 HW-A 직원 선택 시도 | 이미 카드 지급된 직원에게 두 번째 카드 차단 |
| 11 | A 선택 → 회수, 사유 입력 | 기존 A→직원 A 할당 종료, 회수자/시각/사유 저장 |
| 12 | 출근 버튼 → 회수된 A 태그 | INACTIVE / CARD_UNASSIGNED |
| 13 | A를 HW-A 직원에게 다시 할당한 뒤 **재할당 버튼**으로 HW-B 직원에게 이전(사유 입력). GUI에서 A 출근/퇴근 각 1회(4초 간격) | 기존 할당 회수 및 새 할당, 직원 B 근태 생성, REASSIGNED 감사 로그 |
| 14 | A의 할당 이력을 화면에서 확인(기존 근태 보존은 DB 체크포인트로 검증, 추가 태그 금지) | 06의 근태·이벤트 완전 보존 |
| 15 | A 선택 → 활성화/비활성화 → 비활성화. GUI 출근 버튼 후 A 태그 | INACTIVE / CARD_DISABLED, 기존 할당 유지 |
| 16 | A 재활성화. GUI 정상 종료 후 **CLI EXE** 실행, A 태그 → 4초 이상 후 A 재태그하여 출근/퇴근. CLI 정상 종료, GUI 재실행 | 기존 AUTO 호환, 정상 사용 복원 |
| 17 | A 선택 → 분실·파손·불량 → 분실, 사유 입력, 대체 카드 선택 없이 저장. GUI에서 A 출근 시도 | INACTIVE / CARD_LOST, 기존 할당 종료 |
| 18 | GUI 정상 종료. 실제 C, D를 HW-C, HW-D로 등록하고 각각 직원 C, D에게 할당. C 파손, D 불량 처리(대체 없이, 사유 입력). GUI 재실행 후 C, D 각각 출근 시도 | CARD_DAMAGED / CARD_DEFECTIVE, 할당 종료 |
| 19 | A 선택 → 대체 카드 지급 → 미할당 B 선택(기존 A의 직원 B로 연결). B로 정상 출근/퇴근 | 대체 지급 이력, B→직원 B, 근태 정상 |
| 20 | 합성 HW-X 카드 할당 화면에서 퇴직 HW-R 선택 시도 | 미노출/선택 불가/서버 거절, DB 변화 없음 |
| 21 | GUI 실행 중 관리자 카드 신규 등록 시도 → 차단 확인. GUI 정상 종료 → 관리자 카드 신규 등록 열기 → 별도 창에서 CLI 및 GUI EXE 각각 시작 시도(둘 다 잠금 거절, 실제 카드는 태그하지 않음) → 관리자 UID 입력 영역에 A 태그(저장하지 않고 취소) | 등록 중 출퇴근 앱 잠금, UID만 수신, attendance_events/records 불변 |
| 22 | 등록 화면 종료 확인. GUI EXE 시작 → B 출근/퇴근 각 1회 | 잠금 해제 및 일반 출퇴근 복원 |
| 23 | GUI 상태 유지, 추가 태그/DB 작업 금지. Confirm-Step20 23 실행 | 별도 임시 DB에 감사 로그 INSERT 실패 유도, 할당·감사 로그 롤백 및 정상 재시도, 하드웨어 DB 변화 없음 |
| 24 | 최고 관리자 감사 로그 → RFID 카드 관리/할당 유형별 이벤트·담당자·시각 확인. 가능하면 추가 일반 관리자 활성화 후 로그인하여 조회 제한 확인, 다시 최고 관리자 로그인 | 카드 등록·회수·재할당·활성/비활성·사고·대체 지급 감사 로그; 권한과 마스킹 |
| 25 | GUI, 관리자 GUI 정상 종료. 같은 $cfg로 다시 실행/로그인(추가 태그 금지). 카드·할당·근태 유지 확인 | 무결성/참조 관계/과거 완료 기록 보존 및 체크포인트 최종 PASS |

13번에서 실제 "재할당" 버튼까지 테스트하기 위해 회수된 카드를 먼저 직원 A에게
다시 할당합니다. 15번은 일반 비활성화이므로 할당을 유지합니다. 분실/파손/불량
사고 처리에서는 기존 할당을 종료합니다. 16번 외에는 직원용 GUI의 명시적 버튼
동작을 검사합니다. 14번은 현재 STEP 21 미구현 조회 기능에 의존하지 않고
DB 증거로 원본 근태를 비교합니다.

최종적으로 다음 상태가 확인됩니다.
- 등록 카드 총 5장(A~D + 합성 X).
- A 분실, C 파손, D 불량. B 사용 가능 및 직원 B에게 유효 할당. X 사용 가능 및 미할당.
- 카드 할당 이력 6건(그중 유효 1건), 사고 이력 3건(B는 A의 대체 카드).
- 완료 출퇴근 기록 5건(COMPLETED; 직원 A 1건, 직원 B 4건), RFID 이벤트 17건.
  실패 태그도 기존 설계에 따라 이벤트로 남되 근태 행을 생성하지 않습니다.
- 각 성공 이벤트/근태/할당 이력 관계, 이전 완료 근태 및 반환된 할당의 전체 행 지문,
  감사 로그 순서와 건수, SQLite integrity_check/foreign_key_check 검증.
- checkpoint 25를 확인한 후 25/25 확인 출력. 이는 현장 담당자의 실제 UI 검증 확인과
  프로그램의 DB 증거 검증을 함께 기록하는 것이며 자체적인 하드웨어 인증은 아닙니다.

## 7. 기존 DB v8 마이그레이션 및 운영 전환

**위 독립 DB 테스트가 통과하기 전에 운영 DB를 변경하지 마십시오.**
Core Service/GUI/EXE 모두 v8 대응 소스를 적용했는지 확인하고, 자동 실행을
비활성화한 상태에서 CLI/직원 GUI/관리자 GUI를 정상 종료합니다.

먼저 현재 각 파일의 스키마를 조회합니다. v8인 DB는 재마이그레이션하지 않습니다.
파일명이 attendance_test_v4.db이더라도 실제 버전을 기준으로 결정합니다.

```powershell
$targets = @("data/attendance_dev_test.db", "data/attendance.db", "data/attendance_test_v4.db")
foreach ($db in $targets) {
    if (Test-Path -LiteralPath $db -PathType Leaf) {
        python -c "import sys; from app.database.connection import get_connection; c=get_connection(sys.argv[1],read_only=True); print(sys.argv[1], 'v'+str(c.execute('PRAGMA user_version').fetchone()[0])); c.close()" "$db"
        if ($LASTEXITCODE -ne 0) { throw "DB 조회 실패: $db" }
    } else { Write-Host "존재하지 않음: $db" }
}
```

v7인 DB만 사전 검사 후 한 파일씩 적용합니다. v8은 완료 상태, v6 이하는 기존
순차 마이그레이션이 선행되어야 합니다. 운영 파일의 v7→v8 적용은 승인된
업무 중단 시간에만 수행하십시오. 예시(각 파일의 v7 확인 후 해당 블록만 실행):

```powershell
python -m scripts.migrate_card_states --db data/attendance_dev_test.db --check
if ($LASTEXITCODE -ne 0) { throw "사전 검사 실패" }
python -m scripts.migrate_card_states --db data/attendance_dev_test.db --apply
if ($LASTEXITCODE -ne 0) { throw "마이그레이션 실패" }

python -m scripts.migrate_card_states --db data/attendance_test_v4.db --check
if ($LASTEXITCODE -ne 0) { throw "사전 검사 실패" }
python -m scripts.migrate_card_states --db data/attendance_test_v4.db --apply
if ($LASTEXITCODE -ne 0) { throw "마이그레이션 실패" }

# 운영 DB는 dev/독립 DB에서 검증 후 마지막에 진행
python -m scripts.migrate_card_states --db data/attendance.db --check
if ($LASTEXITCODE -ne 0) { throw "사전 검사 실패" }
python -m scripts.migrate_card_states --db data/attendance.db --apply
if ($LASTEXITCODE -ne 0) { throw "마이그레이션 실패" }
```

기존 마이그레이션 스크립트가 생성하는 PRE_MIGRATION_BACKUP 경로를 기록하고
백업을 보존합니다. 위 조회 명령으로 v8을 재확인합니다. 기존 v7 백업과 v7 EXE는
비상 복구용 세트입니다. v8 DB를 예전 EXE로 계속 운영하지 마십시오. 마이그레이션 후
새 근태가 발생한 DB를 예전 백업으로 무조건 되돌리면 그 이후 데이터가 유실됩니다.
복구는 프로그램 정상 종료, 변경 기록 보존, 별도 복구 절차 후 결정하십시오.

개발 DB 수동 확인(기존 BR 지점 기준):
```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

운영 전환: 기존 cli_config.json 내용이 실제 운영 data/attendance.db, 올바른
지점 코드·단말기 코드·HID 모드·외부 로그/백업 경로인지 확인합니다.
테스트 $cfg를 운영 config에 덮어쓰지 않습니다.

```powershell
$prodCfg = (Resolve-Path -LiteralPath .\cli_config.json).Path
python -c "from app.infrastructure.cli_deployment import load_config; import sys; c=load_config(sys.argv[1]); print(c.db,c.branch,c.device,c.mode)" "$prodCfg"
.\cli_dist\cli.exe --config "$prodCfg" --check
if ($LASTEXITCODE -ne 0) { throw "운영 CLI 검사 실패" }
$p = Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList ('--config="{0}" --check' -f $prodCfg) -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "운영 GUI 검사 실패" }
```

이미 직원 GUI 자동 실행을 사용하고 같은 경로로 새 빌드를 배포했다면,
기존 작업/바로가기 경로를 확인한 후 다음 명령으로 재활성화합니다.
```powershell
.\windows\manage_gui_exe.ps1 -Action Status
.\windows\manage_gui_exe.ps1 -Action Shortcut
.\windows\manage_gui_exe.ps1 -Action Enable
.\windows\manage_gui_exe.ps1 -Action Start -ConfirmReady
```

기존 CLI 작업에서 GUI로 전환하는 경우 기존 설치의 STEP 16.3.8 스크립트의
DisableLegacy → 정상 종료 → Switch -ConfirmReady 절차를 적용합니다. 작업이 아직
없으면 Register를 사용합니다. CLI와 GUI의 예약 작업을 동시에 활성화하지 않습니다.
Windows 재로그온/부팅 후 GUI가 자동 실행되는지, 운영 DB에 연결되는지, 테스트
설정이 아닌지 검사합니다. 운영 중 실제 출퇴근은 업무 상황에 맞춰 정상 처리합니다.

## 8. 커밋

```powershell
git add scripts/card_hardware_integration_test.py tests/test_admin_card_hardware_acceptance.py STEP20_14_README.md STEP20_14_TEST_RESULTS.txt
git commit -m "test(rfid): add isolated v8 card lifecycle and hardware acceptance checks"
```

DB 파일, 테스트 카드 UID가 포함된 로그/백업/manifest, 실행 기록, 배포 빌드 및
개인 정보를 커밋하지 마십시오. STEP20.14는 Windows 현장에서 25개 확인 지점,
새 EXE, 자동 실행을 검증한 후 완료 처리합니다.
