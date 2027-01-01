# STEP 23 PART 2 · 다음 근무일 출근

STEP 23 PART 1 적용본에 병합하는 차등 패치입니다. 기존 파일을 백업하고 프로그램과 자동 재시작을 종료한 후 프로젝트 루트에 압축을 풉니다. DB·설정·EXE는 들어 있지 않습니다. v11 전용 정책이며 이전 지원 버전은 기존 동작을 유지합니다. 운영 DB는 변경하지 않습니다.

## 개발 DB에서 실행

PowerShell에서 아래를 실행합니다. 출력된 DB 경로가 data/attendance_dev_test.db와 같고 v11, HID 모드인지 확인하세요. v10이면 PART 1 안내에 따라 먼저 마이그레이션합니다. user_version만 바꾸면 안 됩니다.

~~~powershell
python -m unittest discover -s tests -p "test_next_day_checkin.py" -v
python -c "from app.infrastructure.cli_deployment import load_config; from app.database.connection import get_connection; from pathlib import Path; c=load_config('cli_config.json'); print(c.db,c.branch,c.device,c.mode); assert c.db==Path('data/attendance_dev_test.db').resolve() and c.mode=='HID'; db=get_connection(c.db,read_only=True); print(db.execute('PRAGMA user_version').fetchone()[0]); db.close()"
python cli_entry.py --config .\cli_config.json --check
python attendance_gui_entry.py --config .\cli_config.json --check
~~~

검사 실패 시 태그하지 마세요. 직원용 프로그램은 한 번에 하나만 실행합니다. 관리자는 별도 창에서 해당 직원의 두 근무일을 포함한 기간으로 조회합니다.

~~~powershell
python attendance_gui.py --config .\cli_config.json
# GUI 종료 후 CLI 시험
python cli_entry.py --config .\cli_config.json
# 관리자
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
~~~

## 판정 기준

- KST 기준 이전 OPEN과 새 출근일이 다르고, 기존 근무가 끝났으며 별개의 새 일정이 분명할 때 전환합니다. 정상·추가·대타 일정은 STEP 22의 유효 구간으로 계산합니다.
- 초기 운영값은 앞당긴 출근 60분, 퇴근 전후 주의 구간 30분입니다. app/services/next_day_checkin_policy.py의 EARLY, EDGE에 정의했습니다. 지각·급여 규칙과 분리됩니다.
- GUI 출근은 새 근무 시작 60분 전부터 종료 전까지 판단합니다. 이전 근무 종료 후 30분 이내, 연속 근무 등 경계가 불명확하면 전환하지 않습니다. 퇴근 버튼은 신규 출근을 생성하지 않습니다.
- 이전 일정과 현재 일정이 분명한 CLI AUTO는 새 일정 시작부터 60분 이내, 종료까지 30분을 초과해 남은 경우에만 다음 근무로 자동 전환합니다. 전날 야간근무의 정상 퇴근은 기존 태그 처리를 유지합니다. 이전 출근이 없는 종료 시각 근처의 AUTO도 검토합니다.
- 일정이 전혀 없으면 날짜가 바뀌고 review_session_max_seconds(기본 16시간)를 초과한 경우에만 GUI 출근으로 전환합니다. 이 경우 AUTO는 검토로 남깁니다. 지정 휴무·승인 휴가·확정 기간 등은 전환을 제한합니다. 같은 날 모호한 다음 근무도 검토합니다.
- 성공하면 이전 출근 및 이벤트를 유지한 채 REVIEW, missing_checkout=1, 퇴근 NULL로 보존합니다. 새 HID 이벤트와 OPEN을 만들고 SYSTEM 감사 로그 2건으로 연결합니다. 실패하면 모두 롤백합니다. 과거 누락 여러 건과 현재 OPEN 1건이 공존할 수 있습니다.
- SHIFT_DIRECTION_UNCLEAR는 태그 이벤트만 REVIEW로 저장합니다. 확정 기간 차단은 ATTENDANCE_PERIOD_LOCKED입니다. 관리자 검토 및 시각 보완 GUI는 PART 3 범위입니다.

## 23.22-B 실물 카드 시험

기존 개발 DB에 전날 OPEN이 있으면 위 직원 프로그램에서 출근 후 퇴근 전에 아래 명령으로 확인합니다. 사번 001은 실제 사번으로 바꿉니다. verify는 읽기 전용이며 최신 두 유효 기록, HID 이벤트와 감사 연결을 확인합니다.

~~~powershell
python -m scripts.next_day_hardware_test verify --db data/attendance_dev_test.db --branch-code BR --employee-code 001
~~~

전날 기록이 없다면 아래 선택 절차로 즉시 재현할 수 있습니다. prepare는 매번 새 임시 폴더에 독립된 v11 DB와 설정을 만듭니다. 기존 DB에서 데이터를 가져오지 않습니다. 시스템 시각도 바꾸지 않습니다. 테스트 전용 10자리 숫자 카드를 사용합니다. 첫 태그는 PowerShell 입력 프롬프트에서 카드 등록용으로 받고 전날 OPEN과 이틀간 일정을 준비합니다. 두 번째 태그는 60분 안에 직원 GUI에서 출근 버튼을 누르고 찍습니다. 출근 성공, 이름과 시각, 이전 퇴근 누락 안내를 확인합니다. 직원 프로그램 종료 후 결과를 검사합니다.

~~~powershell
$demo = python -m scripts.next_day_hardware_test prepare
if ($LASTEXITCODE -ne 0 -or !$demo) { throw "준비 실패" }
python attendance_gui.py --config "$demo"
python -m scripts.next_day_hardware_test verify --db (Join-Path (Split-Path $demo) demo.db) --employee-code 001
~~~

CLI는 별도 새 시나리오로 자동 태그를 확인합니다. CLI 창에 포커스를 두고 한 번 태그한 후 종료합니다.

~~~powershell
$cliDemo = python -m scripts.next_day_hardware_test prepare
if ($LASTEXITCODE -ne 0 -or !$cliDemo) { throw "준비 실패" }
python cli_entry.py --config "$cliDemo"
python -m scripts.next_day_hardware_test verify --db (Join-Path (Split-Path $cliDemo) demo.db) --employee-code 001
~~~

각 테스트 후 설정 경로를 확인하고 테스트 카드 UID가 포함된 해당 임시 폴더와 백업을 정리하세요. verify는 저장 결과만 검사합니다. 장치 연결 및 화면 표시 여부는 별도로 확인해야 합니다.

## Windows 배포

기존 EXE에는 패치가 반영되지 않습니다. 실행 중인 프로그램과 자동 시작을 중지하고 기존 cli_dist와 gui_dist를 별도 보관한 다음 빌드합니다.

~~~powershell
.\windows\build_cli.ps1 -PythonPath (Get-Command python).Source
.\windows\build_gui.ps1 -PythonPath (Get-Command python).Source
python -m unittest discover -s tests -v
~~~

실물 시험 명령에서 python cli_entry.py를 .\cli_dist\cli.exe로, python attendance_gui.py를 .\gui_dist\attendance_gui.exe로 바꾸어 재확인합니다. GUI 종료 이후 verify를 실행합니다. 이 패치에서 실제 Windows EXE 빌드·화면 및 USB 장치 시험은 수행하지 않았습니다.
