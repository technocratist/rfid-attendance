# STEP 17.8 — 화면 전환 및 관리자 GUI 기본 동작 통합 테스트

## 적용 방법

STEP 17.7까지 적용한 프로젝트 루트에 ZIP의 내용물을 병합합니다.
이번 단계는 테스트 및 테스트 실행 편의 기능만 추가합니다.
기존 app/ 코드, 출퇴근 CLI 및 직원용 GUI, SQLite 연결/WAL 설정, 인증 정책,
백업/복구 코드, DB 스키마, 설정, EXE는 변경하지 않습니다.
운영 attendance.db 및 cli_config.json은 ZIP에 포함하지 않습니다.
새로운 의존 패키지는 필요하지 않습니다.

## 테스트 명령어

Windows 데스크톱에서 PowerShell을 열고 프로젝트 루트로 이동하여
기존 가상환경을 활성화한 상태로 실행합니다.

### 1. STEP 17.8에서 추가한 테스트만 실행

    python -m unittest discover -s tests -p "test_admin_integration.py" -v

총 11개: 실제 SQLite/Service 통합 테스트 4개, Tkinter 실제 창 통합 테스트 7개.

### 2. STEP 17 전체 관리자 GUI 통합 테스트 (권장)

    python -m scripts.run_admin_gui_tests --require-gui

기존 test_admin_*.py (17.1~17.8) 및 test_gui_navigation.py,
test_page_navigator.py, test_auth_gui.py를 모두 실행합니다.
기존 초기 인증 프로토타입의 GUI 접근 관문도 함께 확인하되
STEP 18 계정 관리 기능을 구현하거나 변경하지 않습니다.
실패, 오류, SKIP이 하나라도 있으면 종료 코드 1을 반환합니다.

디스플레이가 없는 CI 등에서 실행 가능한 테스트만 확인하려면:

    python -m scripts.run_admin_gui_tests

이 명령은 SKIP을 성공으로 간주하는 것이 아니라 데스크톱 검증 미완료 경고를 출력합니다.
단, 일반 unittest와 동일하게 실패/오류가 없을 때 종료 코드 0을 반환합니다.

### 3. STEP 01~17.8 전체 회귀 테스트

    python -m unittest discover -s tests -v

기존 CLI/직원 GUI, DB, 실제 카드 입력 로직, 장애 복구, 백업 등의 전체 회귀 검사입니다.
기존 Rich는 STEP 16.1의 의존성입니다. 설치 여부 확인:

    python -c "import rich; from importlib.metadata import version; print(version('rich'))"

실제로 설치되지 않은 경우에만 기존 프로젝트의 requirements를 설치합니다.

    python -m pip install -r requirements-step16.1.txt

Windows EXE 빌드 의존성은 이번 단계에서 새로 설치/빌드할 필요가 없습니다.

## STEP 17.8 신규 통합 테스트

| 테스트 | 기대 결과 |
|---|---|
| 설정 파일 → 실제 인증 → 대시보드 → 시스템 상태 → 완료 백업 | 동일 DB/설정 사용, 대상 지점 데이터만 집계, 조회 작업이 DB 내용을 변경하지 않음 |
| 신규 출퇴근 기록 생성 후 새로고침 | 현재 근무와 당일 출근 집계 갱신, 다른 지점 제외 |
| 미존재 DB로 컨텍스트 생성 | 안전한 인증 오류, DB 자동 생성 없음 |
| 스키마 불일치 | 실제 버전 표시, 인증 실패 및 기존 세션 무효화, 테스트 DB 정상 복구 후 재로그인 |
| 실제 로그인 → 10개 메뉴 순회 | 헤더/선택 메뉴/표시 화면 일치, 캐시 재사용, 실제 대시보드/백업 표시 |
| 실제 홈 및 시스템 화면 창 크기 조정 | 최소/확대 창에서 주요 기능 버튼, 상태 표시줄, 시스템 값 영역이 부모 영역 안에 위치 |
| 운영 GUI 내부 공통 모달 | 취소 동작, UID 입력 검증, 앞자리 0 보존, grab 해제, DB 변경 없음 |
| DB 조회 오류 → 복구 | 이전 수치 제거, 오류 색상, 재조회 버튼 복구, 정상 수치 재표시 |
| 화면 이동 오류 | 이전 페이지 및 메뉴 복구, 예외 내부 문자열 미표시, 정상 이동 후 footer 원복 |
| 초 단위 시계 → 로그아웃 → 재로그인 | 시계만 갱신, DB 반복 점검 없음, 기존 타이머 취소, 새 시계 시작 |
| 실제 스키마 불일치 → 화면 이동 | 변경된 버전 표시, 기존 세션 종료 및 로그인 화면으로 복귀 |

추가로 기존 STEP 17 테스트들이 프로그램 시작/미리보기, 화면 전환 롤백,
레이아웃 크기 정책, 공통 버튼/Entry/Combobox/Checkbutton/Treeview,
입력 및 확인 다이얼로그, 대시보드 SQL, DB 및 백업 오류 등을 검증합니다.

모든 신규 DB 테스트는 TemporaryDirectory 내의 독립 schema-v1 DB를 생성합니다.
테스트용 두 지점 및 가상 직원을 사용합니다. 실제 RFID 리더기나 실제 운영 DB는 필요하지 않습니다.
프로그램 내부에 테스트 계정/샘플 데이터는 추가되지 않습니다.
DB 장애는 임시 DB 또는 해당 테스트의 조회 함수에만 발생시킵니다.
모달 입력에 4초 안전 타임아웃을 적용하며 OS의 실제 메시지 처리 및 콜백 오류도 확인합니다.

## Windows 수동 확인 체크리스트

자동 테스트는 위젯 배치 범위와 동작을 검증하지만 Windows 화면의 글꼴,
DPI, 한글 렌더링, 실제 디자인의 품질을 모두 보장하지는 않습니다.

1. 다음 명령으로 전체 레이아웃을 확인하고 10개 메뉴를 모두 순회합니다.

       python admin_gui.py --preview-layout

2. 창을 확대/축소하고 사이드바 스크롤, 헤더/본문/상태 표시줄 경계를 살펴봅니다.
3. 공통 UI 및 팝업 미리보기에서 입력/선택/취소/확인/스크롤을 확인합니다.

       python admin_gui.py --preview-styles
       python admin_gui.py --preview-dialogs

4. 대시보드와 시스템 관리 가상 데이터의 표시 및 새로고침을 확인합니다.

       python admin_gui.py --preview-dashboard
       python admin_gui.py --preview-system

5. 실제 설정을 사용해 기존 관리자 로그인, 홈/시스템 화면, 지점 및 시스템 상태를 확인합니다.

       python admin_gui.py --config .\cli_config.json

6. 로그아웃 후 로그인 화면 복귀, 재로그인, 정상 창 종료 확인.
   실제 운영 DB에서는 DB 파일 이름 변경, WAL/SHM 파일 삭제, 강제 훼손,
   백업 파일 변조 등 장애 테스트를 수행하지 마세요.
7. --require-gui 검사가 실패/오류/SKIP 없이 완료되고 수동 확인 및 전체 회귀 테스트가
   성공하면 STEP 17 검증 완료로 기록합니다.

## 작성 환경 실제 테스트 결과

Linux / Python 3.12.16 / SQLite 3.55.0 / Tk 9.0
운영 Windows와 달리 현재 그래픽 DISPLAY 및 Rich 패키지가 없습니다.

| 범위 | 전체 | 통과 | 실패 | 오류 | SKIP |
|---|---:|---:|---:|---:|---:|
| 신규 STEP 17.8 | 11 | 4 | 0 | 0 | 7 |
| STEP 17 관리자 GUI 통합 | 214 | 152 | 0 | 0 | 62 |
| 전체 회귀 테스트 | 665 | 588 | 1 | 1 | 75 |

전체 회귀 테스트 중 실패/오류는 기존 CLI의 Rich 의존성 누락에 해당합니다.

- test_packaged_cli.DeploymentTests.test_self_test_works_without_config_or_external_db:
  기존 cli_entry.self_test()의 rich.console import에서 ModuleNotFoundError 발생.
- test_rich_cli_output: rich 패키지 없음으로 테스트 모듈 import 실패.

Rich 관련 전체 테스트 수는 Rich 설치 후 달라질 수 있습니다(이번에는 import 실패가 1개 항목으로 집계됨).
기존 CLI/SQLite 코드를 변경하거나 오류 테스트를 건너뛰도록 수정하지 않았습니다.
Windows의 정상 가상환경에서 위 명령어로 전체 검증을 마무리해야 합니다.
--require-gui는 이 환경에서 SKIP 62개로 종료 코드 1을 반환하는 것도 확인했습니다.
실제 GUI 테스트가 SKIP된 상태를 STEP 17 전체 검증 통과로 간주하지 않습니다.

## 파일 구성

    scripts/run_admin_gui_tests.py
    tests/test_admin_integration.py
    STEP17_8_README.md
    STEP17_8_ADMIN_GUI_TEST_RESULTS.txt
    STEP17_8_FULL_REGRESSION_RESULTS.txt

커밋 메시지:

    test(admin-gui): add integrated navigation and system status tests
