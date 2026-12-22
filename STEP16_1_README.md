# STEP 16.1 — CLI UI/UX 개선 (Rich)

## 적용 범위

STEP 16(백업·복구 연계판)까지 적용된 Python 3.12+ 프로젝트에 덮어쓰는
패치다. STEP 17/18 관리자 GUI가 이미 설치되어 있어도 호환된다.
Service, Repository, DB 스키마, RFID 파서/입력 핸들러, 기존 비프음,
감사 로그, 백업 worker, Windows 자동 실행 스크립트는 변경하지 않는다.
STEP 16.1은 화면 출력 계층과 CLI에서 그 출력 계층을 호출하는 부분만 변경한다.
실제 DB, 운영 로그, 직원 개인정보, 실행 파일 및 가상환경은 포함하지 않는다.

## 1. 설치

Windows 작업 스케줄러의 기존 작업이 실행 중이라면 먼저 Disable하고
CLI가 RFID 입력 대기 중일 때 Ctrl+C로 정상 종료한다. 기존 프로젝트 루트에
ZIP을 풀어 동일 경로의 파일을 덮어쓴다. 기존 pyproject.toml을 덮어쓰지 않고,
별도 requirements-step16.1.txt에서 Rich 버전을 명시한다.

PowerShell, 프로젝트 루트에서 반드시 자동 실행 작업이 사용하는 가상환경의
Python으로 설치한다.

    .\.venv\Scripts\python.exe -m pip install -r requirements-step16.1.txt

설치 확인:

    .\.venv\Scripts\python.exe -m pip show rich

테스트 환경에서 확인된 버전인 Rich 13.9.4를 지정했다. 기존 의존성 관리 정책이
있다면 pyproject.toml에 해당 의존성을 반영하고 프로젝트 방식으로 설치해도 된다.
Rich가 설치되지 않았거나 출력 초기화 오류가 발생하면 CLI는 경고 및 일반 텍스트
모드로 계속 실행한다. 자동 색상 판정은 Rich에 맡기며, 강제로 ANSI를 출력하지 않는다.
Legacy Windows 콘솔에서는 ASCII 테두리를 선택한다. 실제 색상·굵기·글꼴 표현은
콘솔 테마와 설정에 따라 달라진다.

기존 예약 작업은 파일 경로와 실행 방법이 동일하므로 재등록할 필요가 없다.
정상 종료 및 파일 설치를 확인한 다음 기존 설정을 유지하여 재개한다.

    .\windows\manage_autostart.ps1 -Action Enable
    .\windows\manage_autostart.ps1 -Action Start -ConfirmReady

기존 작업에 TEST를 등록한 상태이면 그대로 MANUAL_TEST로 실행된다.
정상 출퇴근을 기록하는 HID 모드 등록은 STEP 15의 절차에 따르며, 반드시 먼저
격리된 테스트 DB에서 확인한다. 기존 예약 작업이 Running/Queued이면 Start하지 않는다.

## 2. DB 없는 화면 미리보기

    .\.venv\Scripts\python.exe -m scripts.preview_cli

가상 직원 이름, 시각 및 결과 8개를 표시한다. DB 연결/비프음/자동 백업
상태는 샘플로만 표시되며 실제 데이터베이스를 열거나 기록/로그/백업을 만들거나
비프음을 내지 않는다. 서로 독립적인 결과 예시이므로 실제 태그 처리 순서를
나타내는 것은 아니다.

docs/STEP16_1_cli_preview.png는 이 미리보기의 실제 Rich 출력(ANSI)을
한국어 모노스페이스 글꼴과 터미널 팔레트로 재현한 검토 이미지다.
실제 Windows CMD 스크린샷은 아니다.

## 3. 결과 및 표시

| Outcome | 화면 라벨 | 색상 |
|---|---|---|
| CHECK_IN | 출근 완료 | 밝은 초록 |
| CHECK_OUT | 퇴근 완료 | 밝은 청록 |
| DUPLICATE | 중복 태그 | 노랑 |
| UNREGISTERED | 미등록 카드 | 밝은 빨강 |
| INACTIVE | 사용 불가 | 빨강 |
| REVIEW | 관리자 검토 필요 | 밝은 자홍 |
| INVALID | 잘못된 입력 | 밝은 빨강 |
| 처리/출력 오류 | 오류 문구 | 밝은 빨강 |
| 비프음 재생 경고 | 경고 문구 | 노랑 |

직원 이름 및 태그 시각은 굵은 글자로 표시한다. 날짜는 KST이며 태그 시각을
표시한다(화면 출력 시각으로 대체하지 않음).
직원 이름과 사유를 Rich markup으로 해석하지 않고 제어문자를 제거한다.
색상 외의 명시적인 상태 라벨을 항상 유지한다.

시작 패널에 지점/단말, DB 연결/스키마, 활성 단말, 입력 모드, 시스템 시간
차단 여부, 비프음 설정, 자동 백업 스레드 시작 상태를 표시한다.
LOCAL은 외부 NTP 동기화 또는 정확한 UTC 검증을 의미하지 않는다.
비프음 ON은 재생 옵션이 켜져 있다는 뜻이지 소리가 실제 발생한다는 보장이 아니다.
백업 ON은 worker.start() 성공만 나타내며 최초 백업 성공/최근 복구 가능 여부는
기존 로그 및 scripts.db_backup list/verify로 확인한다. 실시간 상태 대시보드는
아니다. 실행 중 시간 이상이 발생하면 해당 태그 결과에 SUSPECT 경고를 표시한다.
화면 자동 새로고침, 커서 이동, Raw Input, 키보드 후킹은 사용하지 않는다.
RFID 키보드 입력은 현재와 동일하게 콘솔 포커스 및 Enter가 필요하다.

## 4. 일반 텍스트 모드

파이프/파일 리디렉션, NO_COLOR 환경 설정, TERM=dumb 및 색상이 없는 터미널
환경은 일반 텍스트를 사용한다. 직접 실행으로 강제 선택하는 옵션:

    .\.venv\Scripts\python.exe attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --no-sound --plain

위 예시는 MANUAL_TEST이며, 실제 출퇴근 기록을 쓰는 --hid는 의도적으로
사용할 때에만 추가한다. 이 직접 실행 방법은 기존 STEP 15 런처 중복 실행
잠금을 우회할 수 있으므로 기존 런처를 종료한 뒤 진단용으로만 사용한다.

## 5. 로그 및 오류 경계

Rich Console/Text는 터미널 전용이다. 기존 logging 모듈과 handler를
변경하지 않는다. 로그는 UTF-8 평문, 기존 TAG_COMMITTED 및 FAILURE
형식, 개인정보 제한을 유지한다. APP_START step 값만 16.1로 업데이트된다.
Service가 COMMIT을 확인한 후에만 결과를 출력하고 비프음을 재생한다.
화면 출력 실패 시 로그 commit=YES 및 재태그 금지 경고를 유지하고 기존대로
오류 종료하며, 이미 완료된 DB 저장을 되돌리거나 자동 재처리하지 않는다.
초기 Rich 사용 불가 시 CLI_RICH_UNAVAILABLE 경고를 기록하되 프로그램은
일반 텍스트 모드로 실행한다.

## 6. 프로젝트 구조

    attendance_cli.py                  # 수정: Rich 선택, UI 호출, 상태 전달
    app/cli/output_handler.py          # 수정: 기존 평문 화면 유지 및 시작 상태
    app/cli/rich_output.py             # 신규: Rich 화면 및 입력 프롬프트
    scripts/preview_cli.py             # 신규: DB 없는 가상 화면 미리보기
    requirements-step16.1.txt          # 신규: Rich 의존성
    tests/test_rich_cli_output.py      # 신규: 출력, 색상, 상태, 로그/비프음 연계
    docs/STEP16_1_cli_preview.png
    STEP16_1_README.md
    STEP16_1_TEST_RESULTS.txt

## 7. 검증

    .\.venv\Scripts\python.exe -m unittest discover -s tests -p test_rich_cli_output.py -v
    .\.venv\Scripts\python.exe -m unittest discover -s tests -v

Linux Python 3.12.16 / Rich 13.9.4 환경: 신규 테스트 16개 통과,
전체 258개 구성 중 238개 통과, GUI 테스트 20개 생략. Linux 가상 터미널에서
자동 Rich 선택, 입력 프롬프트, 실제 임시 SQLite CHECK_IN 커밋, 평문 로그,
EOF 종료를 추가 검증했다. 운영 DB 또는 실제 RFID는 사용하지 않았다.
Windows CMD 및 Windows Terminal의 실제 색상/한글/비프음/자동 실행은
사용자 PC에서 추가 확인이 필요하다.
