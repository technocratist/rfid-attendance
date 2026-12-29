# STEP 18.4 — 최초 관리자 회원가입 화면

## 적용 방법

STEP 18.3까지 적용한 프로젝트 루트에 ZIP 내용을 병합합니다.
기존 운영 DB, cli_config.json, EXE, 가상환경 및 실제 계정 정보는 포함하지 않습니다.
DB 마이그레이션, Python 패키지 추가, 기존 계정 초기화는 필요하지 않습니다.
이번 단계에서는 운영 DB 대신 아래의 독립 테스트 DB를 사용하세요.

## 구현 범위

- 관리자 GUI 시작 시 AuthController에서 AuthService.can_register_first_admin() 호출.
- 계정 행이 0개이고 인증 설정 및 지점 검증이 성공한 경우에만 최초 관리자 회원가입 화면 표시.
- 기존 계정이 한 행이라도 존재하면(활성·비활성·지원하지 않는 해시 포함) 공개 회원가입 화면 미표시.
- 회원가입 화면은 STEP 17 공통 Theme, panel, entry, button, set_invalid를 재사용합니다.
- 아이디, 이름, 비밀번호, 비밀번호 확인 입력. 비밀번호 두 필드는 기본 마스킹 및 선택값 자동 복사 방지(exportselection=False).
- 키보드 Tab 이동, Enter 및 숫자키패드 Enter 제출, 버튼 연속 제출 방지.
- 기존 18.2 등록 규칙을 Service에서 그대로 적용. 별도 GUI 유효성 규칙이나 SQL INSERT 없음.
- 등록 실패 시 비밀번호 두 필드를 삭제하고 아이디와 이름은 유지합니다.
  필드 오류는 공통 invalid 스타일과 해당 필드 포커스로 표시합니다.
- 성공하면 AuthService가 활성 계정과 SYSTEM/CREATE 감사 로그를 단일 트랜잭션에서 커밋.
  가입 폼을 제거하고 로그인 화면 이동. 자동 로그인이나 보호 메뉴 접근은 허용하지 않습니다.
- 중복 창에서 먼저 가입한 경우 기존 Service의 최종 트랜잭션 검사에서 등록 차단,
  기존 폼을 제거하고 로그인 화면으로 전환. 실패한 작업의 결과가 불확실하면
  등록 가능 상태를 다시 확인하고, 확인할 수 없을 때는 공개 가입 및 로그인 모두 비활성화합니다.
- 첫 등록 이후 프로그램 재실행 시 공개 회원가입 화면을 표시하지 않습니다.
- 비밀번호 원문은 정상 Service/Repository 저장 경로, 감사 로그에 저장하지 않습니다.
  GUI 입력 삭제는 Python/Tk 프로세스 메모리의 완전한 지우기를 보장하는 기능은 아닙니다.

## 과도기 주의: STEP 18.5

이번 ZIP은 회원가입 화면만 연결합니다. 기존 AuthService의 로그인·세션 처리와
로그인 화면은 아직 고정 admin 아이디를 사용하는 종전 방식입니다.
회원가입 폼은 18.2의 정책에 맞는 다른 아이디도 저장할 수 있지만,
**admin 이외의 등록 아이디는 STEP 18.5가 적용될 때까지 로그인할 수 없습니다.**
등록 화면과 등록 성공 후 로그인 화면에 안내합니다.
다른 아이디를 잘못 등록했다고 해서 계정을 삭제하거나 콘솔 초기화로 덮어쓰지 마세요.
이번에는 임시 DB에서 admin 아이디로 등록하여 기존 로그인을 검증하고,
다른 아이디 등록은 별도의 임시 DB에서 가입 차단까지만 검증합니다.
실제 운영 DB 등록은 STEP 18.5 및 인증 통합 검증 이후 권장합니다.

## 수동 테스트 (Windows PowerShell)

프로젝트 루트에서 기존 가상환경을 활성화합니다.
다음 명령은 매번 새로운 임시 경로 및 schema_v1을 사용합니다.
기존 attendance.db 및 운영 데이터에는 접근하지 않습니다.

    $testDb = Join-Path ([System.IO.Path]::GetTempPath()) ("rfid-step18-4-" + [guid]::NewGuid().ToString("N") + ".db")
    python -c "import sys; sys.path.insert(0, 'tests'); from test_auth_service import make_db; make_db(sys.argv[1])" "$testDb"
    python admin_gui.py --db "$testDb" --branch-code BR

테스트 DB에 관리자 행이 없는 최초 시작에서 회원가입 창이 표시됩니다.

1. 이름을 비우거나 아이디를 잘못 입력, 짧은 비밀번호 입력, 다른 비밀번호 확인 입력.
   오류 표시, 등록 실패, 수정 가능 상태, 비밀번호 필드 삭제를 확인합니다.
2. 아이디 admin, 임의 이름, 동일한 15~128자 테스트용 비밀번호를 두 번 입력하여 등록.
3. 등록 성공 메시지와 기존 로그인 화면으로의 전환, 대시보드 자동 진입 금지를 확인합니다.
4. 같은 비밀번호로 직접 로그인하고 관리자 대시보드로 이동하는지 확인합니다.
5. 종료하고 동일한 $testDb로 실행하여 최초 회원가입 화면이 재표시되지 않는지 확인합니다.
6. 별도의 새 임시 DB를 생성하고 두 개의 관리자 GUI를 같은 DB로 실행합니다.
   첫 창 등록 후 두 번째 창에서 등록을 요청하면 두 번째 등록은 차단되고 로그인 화면으로 전환됩니다.
7. 다른 임시 DB에서 admin이 아닌 아이디 등록 후 STEP 18.5 적용 안내 및 로그인 비활성화를 확인합니다.
8. 창 크기 조정, 키보드 Tab/Enter, 비밀번호 마스킹, 오류 메시지 표시를 확인합니다.

기존 운영 계정이 있는 DB에서는 처음부터 로그인 화면이 표시됩니다.
운영 계정을 삭제하거나 DB를 초기화하는 테스트는 하지 마세요.

## 자동 테스트

신규 전용 테스트:

    python -m unittest discover -s tests -p "test_admin_registration_gui.py" -v

기존 인증 GUI 회귀 테스트:

    python -m unittest discover -s tests -p "test_auth_gui.py" -v

기존 STEP 17 GUI 및 인증 호환성 검사 (desktop 환경):

    python -m scripts.run_admin_gui_tests --require-gui

전체 프로젝트 회귀 검사 (필요 시 / STEP 18.11에서 검증):

    python -m unittest discover -s tests -v

STEP 18.4 전용 테스트 25개 중 Headless 테스트 21개 정상 통과,
실제 Tk 테스트 4개는 작업 환경에 그래픽 DISPLAY가 없어 SKIP.
Headless 검증은 실 SQLite DB 및 기존 AuthService + 화면 생명주기 테스트 더블,
실제 제출 핸들러를 테스트합니다. 실제 위젯/레이아웃 검증은 Windows에서 실행해야 합니다.

호환성 테스트 결과:
- STEP 17 관리자 GUI 테스트 러너(18.1/18.2/18.4 테스트 포함): 295개 실행, 229개 통과, 66개 SKIP.
- password_hasher: 24/24, AuthService: 26/26 통과.
- 위 호환성 테스트 합계: 345개 중 279개 통과, 66개 SKIP, 실패/오류 0.
  전용 25개 테스트는 러너에 포함되므로 합계에 중복 가산하지 않았습니다.
- 전체 프로젝트 회귀 테스트 및 Windows 실기/EXE 검증은 이번 단계에서 수행하지 않았습니다.

## 파일 구성

    app/gui/auth_controller.py
    app/gui/auth_views.py
    tests/test_admin_registration_gui.py
    tests/test_auth_gui.py
    STEP18_4_README.md
    STEP18_4_TEST_RESULTS.txt
    STEP18_4_COMPATIBILITY_RESULTS.txt

추천 커밋:

    feat(auth): add first administrator signup GUI and one-time registration gate
