python attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --hid



프로그램 설치
- sqlite
- DB Browser for sqlite
- VS Code + PowerShell + venv + pip


파이썬 잘 깔려있니
- python --version
- python -m pip --version
- where.exe python



// 익스텐션 설치
- VS Code Extensions 설치 - Python, Pylance, Python Debugger, Ruff



// VS Code 들어가서 프로젝트 폴더 생성
- mkdir rfid-attendance
- cd rfid-attendance
- code .



// 파이썬 가상환경 생성
Ctrl + `// 터미널
python -m venv .venv // 
py -3.13 -v venv .venv // 버전 명시



// 가상환경 활성화
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned // PowerShell 실행 정책으로 가상환경 활성화 차단 되어 있는 경우 해제.
.\.venv\Scripts\Activate.ps1 // 가상환경 활성화



// 파이썬 인터프리터 지정
Ctrl Shift P
Python: Select Interpreter
Python 3.13 (.venv)



// 기존 터미널 닫고 다시 새 터미널 열어서 활성화 여부 확인
Ctrl `
Ctrl `
python -c "import sys; print(sys.executable)"
C:\Projects\rfid-attendance\.venv\Scripts\python.exe // 경로에  .venv가 있어야해



// 폴더 만들자.
mkdir app, scripts, tests, data, backups, exports, logs

디렉터리	역할
.venv/	프로젝트 전용 Python 가상환경
app/	실제 프로그램의 업무 로직
scripts/	개발 및 하드웨어 테스트 스크립트
tests/	자동화 테스트 코드
data/	SQLite DB 파일
backups/	DB 백업 파일
exports/	CSV 내보내기 파일
logs/	프로그램 실행 로그



// 파일 만들자
New-Item attendance_cli.py -ItemType File
New-Item pyproject.toml -ItemType File
New-Item .gitignore -ItemType File
New-Item README.md -ItemType File
New-Item app\__init__.py -ItemType File

attendance_cli.py	프로그램 실행 진입점(Entry Point)		필수
// Entry Point (Main.java나 Application.java와 유사)

pyproject.toml	프로젝트 메타데이터 및 패키지, 개발 도구 설정	권장
// pom.xml, build.gradle, package.json 과 비슷함
// venv + pip 환경에서도 사용 가능, uv 전용 파일은 아님.
// 프로젝트 이름 및 버전
// 지원하는 Python 버전
// 의존성 패키지
// 빌드 시스템 설정
// Ruff, pytest 등의 개발 도구 설정

.gitignore	Git 	버전 관리 제외 대상 설정			권장
// 

README.md	프로젝트 설명 및 사용 방법 문서			권장
// 프로젝트 개요
// 주요 기능
// 기술 스택
// 개발 환경 구축 방법
// 프로젝트 디렉터리 구조
// 로그램 실행 방법
// 데이터베이스 초기화 방법

app/__init__.py	Python 패키지 선언 및 초기화			권장
// app 디렉터리를 일반적인 Python 패키지(Package)로 인식하도록 하는 파일입니다.
app/
├── __init__.py
├── database.py
├── attendance.py
└── rfid.py

// 다른 Python 파일에서 모듈 불러오기 쌉가능
from app.database import connect_db
from app.attendance import run

패키지 처음 불러올 때 __init__.py 내부 코드가 실행되므로 패키지 초기화 용도로도 사용할 수 있습니다.



○ pip 업데이트 및 개발 패키지 설치
python -m pip install --upgrade pip
// pyproject.toml 기반으로 개발 환경 설치함

python -m pip install -e ".[dev]"
// 이 명령어는 현재 프로젝트를 편집 가능한 형태로 설치하고, 개발용 패키지인 pytest도 함께 설치합니다.
// 소스코드 수정할 때마다 프로젝트 재설치 안해도 됨.

python -m pip list // 뭐 설치 되어 있나
python -m pytest --version // pytest 설치 확인



○ .gitignore 작성
// 가상환경, DB 파일, 개인정보가 포함될 수 있는 백업 파일 및 로그 등이 Git 저장소에 올라가지 않도록 설정합니다.



○ 최초 자동화 테스트 작성
- tests/test_environment.py
python -m pytest -v



○ attendance.db data/ 에 넣어라
python scripts/test_db_connection.py
// db 연결 테스트 해라



○ 로컬 git 설정
git --version
git config user.name // 유저 확인
git config user.email // 유저 확인
git config --global user.name "technocratist" // 등록 안되어 있으면 등록해라
git config --global user.email "technocratist666@gmail.com" // 등록 안되어 있으면 등록해라

Get-Location // 프로젝트 루트 디렉터리 맞니
git status // 초기화 여부
git init -b main // git 루트 초기화
.git 숨김폴더 생겼냐?
없으면 Ctrl ,로 설정 열어 files.exclude 입력 ㄱ
**/.git 제거
git init // 초기화
git check-ignore -v data/attendance.db // db 파일 제외 여부 확인 (.gitignore 제외 규칙 출력 되니)
git add . // 스테이징 에리어 파일 추가
git status // 커밋 대상 확인
git diff --cached --name-only // .venv, .db 등은 없어야 정상이죠
git commit -m "chore: initialize RFID attendance project" // 최초 커밋 생성
git log --oneline // 커밋 이력 확인



○ 깃허브 가서 레포 만들어
rfid-attendance
Local RFID attendance management system using Python and SQLite.

git remote add origin https://github.com/technocratist/rfid-attendance.git // VS Code에서 원격 저장소 등록
git remote -v // 원격 저장소 등록됬는지 확인해
git push -u origin main // 최초 Push

// 인증 에러 나면
git credential-manager --version // Git Credential Manager 설치 확인
git credential-manager configure // Credential Manager 활성화
git config --get credential.helper // 설정 확인
git push -u origin main // 다시 푸쉬

브라우저로 인증하고
git add .
git commit -m "Update attendance CLI"
git push



git status
git add .
git commit -m "feat: implement SQLite database connection"
git push

커밋 메시지 작성 규칙
Conventional Commits 방식을 사용하는 것을 추천합니다.
Prefix	의미			사용 예시
feat	새로운 기능		feat: implement RFID input handler
fix	버그 수정			fix: prevent duplicate RFID tags
refactor	내부 구조 개선		refactor: separate attendance service
test	테스트 코드		test: add overnight attendance tests
docs	문서 작성			docs: update CLI documentation
chore	환경설정 등 관리 작업		chore: initialize project
perf	성능 개선			perf: optimize attendance queries



○ rfid 테스트 하기 전에 테스트 디비 하나 만들어서 해보자.
scripts/seed_test_data.sql로 data/attendance_test.db 초기화 하고 스크립트 넣어서 등록해라

// 잘 들어갔니
SELECT
    employee_code,
    name,
    phone,
    hired_on,
    status
FROM employees
ORDER BY employee_code;

v_card_registry View로 보자
SELECT
    card_number,
    uid,
    name,
    employee_status,
    card_status,
    display_status
FROM v_card_registry
ORDER BY card_number;

// db 무결성 검사
PRAGMA integrity_check;
// 외래키 무결성 검사
PRAGMA foreign_key_check;

// 출퇴근 기록 비어있나
SELECT
    (SELECT COUNT(*) FROM attendance_events) AS event_count,
    (SELECT COUNT(*) FROM attendance_records) AS record_count;




파이썬 테스트 파일 작성
scripts/test_rfid_reader.py

test용 db에 연결할 거 작성
scripts/test_db_connection.py

// db 무결성 검사
integrity_rows = conn.execute(
    "PRAGMA integrity_check"
).fetchall()

integrity_ok = integrity_rows == [("ok",)]

// 외래키 관계 확인
fk_errors = conn.execute(
    "PRAGMA foreign_key_check"
).fetchall()

fk_ok = not fk_errors



// 테스트 해봐
python scripts/test_db_connection.py
python scripts/test_db_connection.py --db data/attendance_test.db



○ db 테스트 끝났으면 올려
git add scripts/test_db_connection.py
git commit -m "test: add SQLite database connection test"
git push



○ 카드 및 직원 조회 레포 작성 후 테스트 해야해
app/database/connection.py
app/repositories/card_repository.py
app/repositories/assignment_repository.py
app/repositories/employee_repository.py
scripts/test_card_lookup.py
python -m scripts.test_card_lookup "0009062148" --db data/attendance_test.db
python -m scripts.test_card_lookup "0001234567" --db data/attendance_test.db
// 잘 나오니
python -m unittest discover -s tests -p test_repositories.py -v
// 자동화 테스트
python -m pytest tests/test_repositories.py -v
// pytest

git add .
git commit -m "feat: implement card and employee lookup repositories"
git push



○ RFID 입력 모듈 작성
app/infrastructure/rfid_reder.py
app/cli/input_handler.py
app/models/rfid_input.py

// 키보드 단순 입력 모의 테스트 (DB 연동 판단 X)
python -m scripts.test_rfid_input
0009062148
0001234567
0006666666
python -m scripts.test_rfid_input --hid
카드 찍어봐

python -m unittest discover -s tests -p test_rfid_input.py -v

git add .
git commit -m "feat: implement reusable RFID input module"
git push



○ 출퇴근 서비스 레이어 작성
app/
├── repositories/
│   ├── attendance_event_repository.py
│   └── attendance_record_repository.py
│
├── models/
│   └── attendance_result.py
│
└── services/
    ├── __init__.py
    └── attendance_service.py

services/__init__.py				Service 패키지 정의
services/attendance_service.py		출퇴근 핵심 비즈니스 로직
repositories/attendance_event_repository.py	RFID 태그 이벤트 저장 및 조회
repositories/attendance_record_repository.py	출퇴근 세션 생성·조회·갱신
models/attendance_result.py			출퇴근 처리 결과 데이터 모델
tests/test_attendance_service.py		Service 자동화 테스트

python -m unittest discover -s tests -p test_attendance_service.py -v
// 07만 테스트
python -m unittest discover -s tests -v
// 전체 테스트

app/cli/		Presentation	CLI 입력 및 출력
app/services/	Business		출퇴근 업무 로직
app/models/	Data Model	계층 간 데이터 전달 객체
app/repositories/	Data Access	SQL 실행 및 데이터 접근
app/database/	Database		DB 연결 및 스키마
app/infrastructure/	Infrastructure	RFID 등 외부 장비 입력 처리
scripts/		Development	개발용 독립 실행 스크립트
tests/		Testing		자동화 테스트

git add .
git status
git commit -m "feat: implement transactional attendance service"
git push






○ 08 중복 태그 및 야간근무 예외 처리 작성

app/
├── services/
│   ├── attendance_service.py      # 기존 코드 보완
│   └── attendance_policy.py       # 출퇴근 예외 정책
│
├── infrastructure/
│   └── duplicate_guard.py         # 중복 태그 방지
│
└── repositories/
    └── settings_repository.py     # 프로그램 설정 조회

tests/
└── test_attendance_policy.py

duplicate_guard.py			신규	Monotonic Clock 기반 중복 방지
attendance_policy.py		신규	근무 세션 예외 정책
settings_repository.py		신규	DB 설정값 조회
test_attendance_policy.py		신규	예외 정책 자동화 테스트
attendance_service.py		수정	예외 처리 모듈 연동
attendance_event_repository.py	수정	마지막 중복 포함 태그 조회
test_attendance_service.py		수정	변경된 정책에 맞춰 테스트 보완

python -m unittest discover -s tests -p test_attendance_policy.py -v
python -m unittest discover -s tests -v
git add .
git status
git commit -m "feat: implement duplicate scan and overnight attendance policies"
git push



○ 09 CLI 화면 출력 및 비프음 재생 작성

rfid-attendance/
│
├── attendance_cli.py              # 정식 실행 코드 작성
│
├── app/
│   ├── cli/
│   │   ├── input_handler.py
│   │   └── output_handler.py      # 신규
│   │
│   └── infrastructure/
│       ├── rfid_reader.py
│       ├── duplicate_guard.py
│       └── sound_player.py        # 신규
│
└── tests/
    └── test_cli_output.py         # 신규

// 가상환경 활성화
.\.venv\Scripts\Activate.ps1
// 수동 테스트 모드
python attendance_cli.py --db data/attendance_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001
// 실제 RFID 리더기 모드
python attendance_cli.py --db data/attendance_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --hid
// 비프음 비활성화
python attendance_cli.py --db data/attendance_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --hid --no-sound
// CLI 실행 옵션
python attendance_cli.py --db 'data/attendance_test.db' --branch-code 'TEST-BR-001' --device-code 'TEST-DEV-001'

python -m unittest discover -s tests -p test_cli_output.py -v
python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: integrate attendance CLI and sound feedback"
git push




○ 10. 실제 RFID 카드 출퇴근 통합 테스트

STEP 10에서는 실제 Windows 노트북과 USB RFID 리더기를 연결하여 다음 항목을 검증해야 합니다.
- 실제 RFID 카드 UID 출력 형식
- 등록된 카드의 출근·퇴근 처리
- 여러 직원의 연속 태그
- 중복 태그 차단
- 미등록 및 비활성 카드 처리
- SQLite 이벤트 및 근무 세션 저장 결과
- 실제 비프음 재생
- 프로그램 종료 및 재실행 이후 근무 상태 유지

// 입력 모듈 테스트

// 가상 환경 만들고 ㄱ
cd E:\dev_python_projects\A. RFID_Attendance_Agent
.venv\Scripts\activate.bat
python -m scripts.test_rfid_input --hid
카드 찍어

// 가상환경 활성화 없이 직접 실행
cd E:\dev_python_projects\A. RFID_Attendance_Agent
.venv\Scripts\python.exe -m scripts.test_rfid_input --hid


scripts/prepare_hardware_test.py	실물 카드 기반 테스트 DB 생성
scripts/inspect_hardware_test.sql	출퇴근 이벤트 및 근무 기록 검증
data/attendance_hardware_test.db 	// 테스트용

python -m scripts.prepare_hardware_test --a "0009062148" --b "0009088606" --c "0009070021" --d "0009598444"
// data/attendance_hardware_test.db 만들어졌니?

// 실제 출퇴근 프로그램
python attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --hid
카드 여러개 찍어봐 ㅇㅇ 찍었으면 테스트용 디비에 데이터 올라갔겠지? db browser 열고 확인해

-- RFID 태그 이벤트 조회
SELECT
    datetime(
        tagged_at,
        'unixepoch',
        '+9 hours'
    ) AS tagged_kst,
    normalized_uid,
    input_source,
    outcome,
    reason
FROM attendance_events
ORDER BY tagged_at, rowid;

-- 근무 기록 조회
SELECT
    employee_name,
    work_date,
    datetime(
        check_in_at,
        'unixepoch',
        '+9 hours'
    ) AS check_in,
    datetime(
        check_out_at,
        'unixepoch',
        '+9 hours'
    ) AS check_out,
    status,
    gross_seconds
FROM v_attendance_summary;

// DB 무결성 검사
PRAGMA integrity_check;
// FK 체크
PRAGMA foreign_key_check;

git add .
git status
git commit -m "test: add RFID hardware integration test tools"
git push



○ 11. 시스템 시간 관리 작성
이번 단계의 핵심은 Windows 시스템 시간이 갑자기 변경되거나 역행했을 때 잘못된 출퇴근 기록이 생성되는 것을 방지하는 것입니다.

2. 기능 명세
기능			구현 내용
Unix Timestamp		UTC 기준 정수형 시간 저장
한국 표준시		KST(UTC+9) 기준 화면 출력
Wall Clock			실제 RFID 태그 시각 측정
Monotonic Clock		시스템 시간 변경 감지
시간 역행 감지		과거 시각으로 변경된 경우 차단
시간 급변 감지		경과시간 차이가 5초 초과 시 차단
누적 시간 편차 감지		프로그램 시작 시점과 비교
Windows 시간 상태 확인	Windows Time Service 상태 조회
Clock Quality		LOCAL / SUSPECT 상태 관리
비정상 태그		REVIEW 이벤트 저장
재시작 대응		DB에 시간 이상 차단 상태 유지
관리자 복구		시간 확인 후 수동 차단 해제
감사 로그			차단 해제 사유 기록

경로: app/infrastructure/system_clock.py
경로: app/repositories/clock_state_repository.py

설정 - 시간 및 언어 - 날짜 및 시간 - Additional settings Sync now

w32tm /query /status
// Windows Time Service 상태와 동기화 정보 확인

python -m scripts.clock_status
// 별도의 시간 진단 스크립트

python -m scripts.release_clock_hold `
    --db data/attendance_hardware_test.db `
    --branch-code TEST-BR-001 `
    --device-code TEST-DEV-001 `
    --reason "시간 동기화 및 근무 기록 검토 완료" `
    --confirm-checked
// 시간 차단 해제
// 차단 해제 시 기존 비정상 이벤트나 근무 기록은 삭제하거나 변경 안 함
// 시간이 여전히 DB의 마지막 정상 단말 이벤트보다 과거라면 차단 해제 거부함.

// 비정상 시간 이벤트 조회
SELECT
    datetime(tagged_at, 'unixepoch', '+9 hours')
        AS tagged_kst,
    normalized_uid,
    clock_quality,
    outcome,
    reason
FROM attendance_events
WHERE clock_quality = 'SUSPECT';

-- 단말기 시간 차단 상태 조회
SELECT
    setting_key,
    value_json,
    updated_at
FROM app_settings
WHERE setting_key LIKE 'clock_hold:%';

// 시간 차단 해제 이력 조회
SELECT
    action,
    target_id,
    reason,
    created_at
FROM audit_logs
WHERE action = 'CLOCK_HOLD_RELEASE';

python -m unittest discover -s tests -p test_system_clock.py -v
python -m unittest discover -s tests -v



○ 12. 오류 및 시스템 로그
STEP 11까지 개발한 RFID 출퇴근 관리 프로그램에 공통 예외 처리, 시스템 로깅, 오류 분류 및 로그 파일 자동 순환 관리 기능을 추가했습니다.

실제 사업장에 프로그램을 배포한 이후 발생하는 장애의 원인을 관리자가 추적할 수 있도록 구성했습니다.

2. 기능 명세
기능		구현 내용
공통 Logger	Python logging 모듈 활용
로그 수준 관리	INFO, WARNING, ERROR, CRITICAL
운영 로그		attendance.log
오류 로그		error.log
로그 시간		KST 기준 밀리초 단위 기록
로그 순환		RotatingFileHandler 활용
오류 코드		예외 유형별 공통 오류 코드 정의
DB 오류		연결, 잠금, 무결성, 저장 오류 처리
RFID 입력 오류	입력 스트림 오류 처리
비프음 오류	경고 기록 및 프로그램 동작 유지
시간 이상		STEP 11 SUSPECT 이벤트 기록
트랜잭션 보호	COMMIT 전후 오류 구분
개인정보 보호	직원 이름, UID 등 로그 기록 제외
프로세스 추적	PID, 이벤트 UUID, 종료 코드 기록

app/infrastructure/logging_config.py
app/models/exceptions.py
app/cli/error_handler.py

// 기존 프로그램 실행
python attendance_cli.py `
    --db data/attendance_hardware_test.db `
    --branch-code TEST-BR-001 `
    --device-code TEST-DEV-001 `
    --hid

// 새로운 --log-dir 옵션 사용 가능
python attendance_cli.py `
    --db data/attendance_hardware_test.db `
    --branch-code TEST-BR-001 `
    --device-code TEST-DEV-001 `
    --hid `
    --log-dir logs/hardware_test

Get-Content .\logs\attendance.log -Tail 30 -Wait
// PowerShell에서 실시간 로그 모니터링 tail -f
Get-Content .\logs\error.log -Tail 30 -Wait
// 오류 로그만 실시간 모니터링

python -m unittest discover -s tests -p test_logging.py -v
python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: implement exception handling and rotating system logs"
git push



○ STEP 13. 관리자 감사 로그 공통 기능

// 감사 로그 전체 조회
python -m scripts.inspect_audit_logs --db data/attendance_hardware_test.db --branch-code TEST-BR-001
// 직원 정보 변경 이력 상세 조회
python -m scripts.inspect_audit_logs --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --table employees --action UPDATE --details

python -m unittest discover -s tests -p test_logging.py -v
python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: implement centralized audit logging"
git push




○ 14. SQLite DB 자동 백업 및 복구 기능 작성
// 수동 백업
python -m scripts.db_backup create --db data/attendance.db
// 백업 목록 조회
python -m scripts.db_backup list --db data/attendance.db
// 백업 검증
python -m scripts.db_backup verify --snapshot "$snapshot"
DB 복구
python -m scripts.db_backup restore --snapshot "$snapshot" --target data/attendance_recovered.db --confirm

python -m unittest discover -s tests -p test_logging.py -v
python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: implement automatic SQLite backup and recovery"
git push



○ 15. Windows 자동 실행 설정

// TEST 모드로 자동 실행 등록
.\windows\manage_autostart.ps1 -Action Register `
  -DbPath ".\data\attendance_hardware_test.db" `
  -BranchCode TEST-BR-001 `
  -DeviceCode TEST-DEV-001 `
  -Mode TEST

python -m unittest discover -s tests -p test_logging.py -v
python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: implement Windows automatic startup using Task Scheduler"
git push


부팅 하고 cmd 자동으로 올라가는지 확인해라. 그리고 HID 모드로 변경해라

// 기존 자동 실행 비활성화
.\windows\manage_autostart.ps1 -Action Disable
// 기존 등록 제거
.\windows\manage_autostart.ps1 -Action Remove -ConfirmReady
// HID 모드로 재등록
.\windows\manage_autostart.ps1 -Action Register `
  -DbPath ".\data\attendance_hardware_test.db" `
  -BranchCode TEST-BR-001 `
  -DeviceCode TEST-DEV-001 `
  -Mode HID
// 즉시 실행
.\windows\manage_autostart.ps1 -Action Start -ConfirmReady





○ 16. CLI 재실행 및 장애 복구 테스트

python -m unittest discover -s tests -p test_cli_recovery.py -v
python -m unittest discover -s tests -v

// 장애 발생 후 읽기 전용 DB 진단
python -m scripts.recovery_status `
  --db data/attendance_hardware_test.db `
  --branch-code TEST-BR-001 `
  --device-code TEST-DEV-001

git add .
git status
git commit -m "test: add CLI restart and database recovery integration tests"
git push





○ 현재 CLI 기능은 전부 개발이 완료되었나? 구동 방식은 어떻게 되지?
윈도우즈 시작 시 python 명령어로 백그라운드로 돌게 되어있나?
CLI.exe 같이 프로그램 패키지도 하나 있었으면 좋겠는데. 윈도우가 구동되면 CLI가 켜질텐데. 실수로 직원이 해당 콘솔 창을 닫으면 다시 켜야하니까.







○ STEP 16.1. CLI UI/UX 개선
- Rich 패키지 도입
- 출퇴근 처리 결과별 색상 적용
- 프로그램 시작 화면 디자인 개선
- 직원 이름 및 출퇴근 시각 강조
- DB 연결 및 시스템 상태 표시
- 기존 비프음 기능 유지
- 파일 로그에는 색상 제어 문자 미포함
- 기존 Service 및 Repository 로직 유지

// Rich 패키지 설치
.\.venv\Scripts\python.exe -m pip install -r requirements-step16.1.txt
// CLI 미리보기
python -m scripts.preview_cli
// 기존 CLI 재실행
.\windows\manage_autostart.ps1 -Action Start -ConfirmReady


python -m unittest discover -s tests -p test_cli_recovery.py -v
python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: STEP 16.1 - enhance CLI UI with Rich terminal output"
git push






○ STEP 16.2 CLI 실행 파일 패키징

STEP 16.2 개발 범위
- PyInstaller를 이용한 Windows EXE 빌드
- Python 및 가상환경 없이 실행 가능하도록 패키징
- 더블클릭을 통한 CLI 실행
- SQLite DB 외부 파일 참조
- 로그 및 백업 경로 관리
- Windows 자동 실행 설정 연동
- 프로그램 중복 실행 방지
- 비정상 종료 및 재실행 테스트
- Windows 바로가기 생성
- 아이콘을 하나 넣고 싶은데. 아이콘 하나 디자인해서 만들고 

개발 시 고려할 사항
특히 다음 세 가지는 반드시 고려하는 것이 좋겠습니다.
- DB 외부 관리: attendance.db를 EXE 내부에 포함하지 않아 프로그램 업데이트 시 기존 데이터 보존
- 중복 실행 방지: 직원이 바로가기를 여러 번 더블클릭하더라도 CLI 인스턴스는 하나만 유지
- 자동 복구: 비정상 종료 시 자동 재실행하고, 일반적인 종료 시에는 바탕화면 바로가기로 재실행 가능하도록 구성

// 기존 자동 실행 설정 제거
.\windows\manage_autostart.ps1 -Action Disable
.\windows\manage_autostart.ps1 -Action Remove -ConfirmReady

// exe 빌드
.\windows\build_cli.ps1 -InstallDependencies

// 운영 설정 작성
Copy-Item .\cli_config.example.json .\cli_config.json

// exe 실행 테스트
.\cli_dist\cli.exe --version
.\cli_dist\cli.exe --self-test
.\cli_dist\cli.exe --check
.\cli_dist\cli.exe

cmd에서 짤리면 wt 설치하고 여기서 돌려라
windows terminal 설치하고
// winget으로 windows ternimal 설치
winget install --id Microsoft.WindowsTerminal -e
Ctrl , - 설정 - 시작 - 기본 터미널 어플리케이션 - Windows Terminal - 저장

// 바탕화면 바로가기 생성
.\windows\manage_cli_exe.ps1 -Action Shortcut

// 윈도우즈 자동 실행 등록
.\windows\manage_cli_exe.ps1 -Action Register
// 즉시 실행
.\windows\manage_cli_exe.ps1 -Action Start
// 상태 확인
.\windows\manage_cli_exe.ps1 -Action Status

python -m unittest discover -s tests -v

git add .
git status
git commit -m "feat: package attendance CLI as Windows executable with autostart and crash recovery"
git push




○ 현재 상태에서 cmd에서 cli로 출퇴근 프로그램 동작하는데 .exe 까지 같이 켜면 어떻게 되지?