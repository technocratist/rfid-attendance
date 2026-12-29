# STEP 18.5 — 아이디·비밀번호 로그인 화면

## 적용 방법

STEP 18.4까지 적용된 프로젝트 루트에 ZIP 내용을 병합합니다.
새 패키지, DB 스키마 변경, 관리자 계정 초기화, 기존 비밀번호 재설정은 필요하지 않습니다.
운영 DB, 설정 파일, 실제 계정 정보, 가상환경 및 EXE는 포함하지 않습니다.
직원용 RFID GUI 및 CLI에는 로그인 UI를 연결하지 않습니다.

## 기능

- 관리자 GUI 최초 실행 시 기존 STEP 18.4의 1회 회원가입 정책을 유지합니다.
- 최초 회원가입 후 가입 폼을 제거하고 아이디/비밀번호 로그인 화면으로 이동합니다.
- 회원가입 시 등록한 아이디(예: first.owner, manager01)에서 직접 로그인할 수 있습니다.
  STEP 18.4에서 admin 이외의 아이디로 등록한 계정도 다시 등록하지 않습니다.
- 아이디와 비밀번호는 모두 입력해야 하며, ID의 ASCII 대소문자/앞뒤 일반 공백 처리 정책은
  STEP 18.2의 normalize_username을 재사용합니다.
- 비밀번호는 STEP 18.3의 NFC/길이 정책 및 scrypt-v1 해시 검증을 그대로 사용합니다.
  비밀번호 대소문자 및 유효한 앞뒤 공백은 변경하지 않습니다.
- 비밀번호 표시 체크박스: 기본 숨김 상태, 체크 시 원문 표시, 해제 시 마스킹.
  제출 시 체크를 해제하고 비밀번호 입력 필드를 삭제합니다. 아이디는 실패 시 보존합니다.
  정상적인 위젯 복사/잘라내기 가상 이벤트를 차단하고 붙여넣기는 허용합니다.
  이는 입력 UI의 노출 완화이며 Python/Tk 메모리의 완전 삭제를 보장하지 않습니다.
- 로그인 버튼 또는 Enter/숫자 키패드 Enter로 제출하고 처리 중 버튼/표시 토글을 비활성화합니다.
- ID 미등록, 형식 불일치, 비활성 계정, 잘못된 비밀번호에는 같은 일반 인증 실패 메시지를 사용합니다
  (기존 잠금/DB/해시 오류는 별도 안전 메시지). 공란은 UI에서 안내하고 DB 로그인 요청을 보내지 않습니다.
- 알 수 없거나 비활성 ID의 정상 길이 비밀번호에는 동일 scrypt 비용의 합성 비교를 실행하고 결과를 버립니다.
  해당 비교값이 일치해도 인증 성공을 허용하지 않습니다. 전체 응답 시간이 항상 동일하다는 보장은 아닙니다.
- 기존 전역 로그인 실패 제한(5회 실패, 300초 잠금, DB의 app_settings 유지)을 통합 적용합니다.
  다른 ID 또는 프로그램 재실행으로 기존 실패 제한을 우회하지 않도록 합니다.
  계정별 잠금 정책으로의 변경 및 로그인 감사로그 보강은 STEP 18.10에서 검토합니다.
- 로그인 성공 및 DB 트랜잭션 커밋 이후에만 AdminApplication을 생성합니다.
  기본 진입 페이지는 home(대시보드)이며 기존 --page 옵션을 유지합니다.
- 예외 시 세션을 해제하고, 부분적으로 만들어진 보호 화면을 정리합니다.
- 계정 상태/해시 재검증은 기존 singleton admin이 아니라 로그인 세션의 admin_id로 조회합니다.
  기존 비밀번호 변경/추가 관리자 등록 Service가 실제 로그인 계정에 작용하도록 연결합니다.
  전체 세션 접근 제어 확장 및 비밀번호 변경 GUI 세부 개발은 예정된 STEP 18.6/18.7에서 진행합니다.

## Service 호환성

    auth.login(username, password)          # STEP 18.5 GUI 및 신규 호출 방식
    auth.login("first.owner", password)     # 실제 등록 ID 예시
    auth.login(password)                    # 기존 Python 테스트/호출과 호환, 고정 admin만 대상

알려진 기존 Python 호출의 단일 비밀번호 방식은 유지하되 새 GUI는 ID와 비밀번호를
반드시 각각 전달합니다. 이름이 없는 새 GUI 입력을 admin 계정으로 대체하지 않습니다.
로그인 성공 시 실제 계정의 admin_id, display_name, branch_id를 담는 기존 AdminSession이 반환됩니다.
admin_id 기반으로 require_session을 검사하고, 세션 계정의 해시 변경/비활성화 시 접근을 차단합니다.

기존 DB 초기설정 scripts.init_admin 콘솔 명령은 운영자용 fixed-admin 초기설정으로 유지합니다.
이미 계정을 생성한 DB에서는 최초 가입을 다시 열거나 새 초기설정으로 덮어쓰지 않습니다.

## 수동 검증 (Windows PowerShell)

STEP 18.4에서 사용한 임시 테스트 DB 경로가 있다면 그대로 사용합니다.

    python admin_gui.py --db "$testDb" --branch-code BR

새로운 독립 DB를 만들 경우:

    $testDb = Join-Path ([System.IO.Path]::GetTempPath()) ("rfid-step18-5-" + [guid]::NewGuid().ToString("N") + ".db")
    python -c "import sys; sys.path.insert(0, 'tests'); from test_auth_service import make_db; make_db(sys.argv[1])" "$testDb"
    python admin_gui.py --db "$testDb" --branch-code BR

1. 최초 가입 화면에서 admin이 아닌 아이디 first.owner 및 임의 테스트용 이름/비밀번호로 등록.
2. 등록 완료 후 로그인 창 표시, 관리자 대시보드 자동 진입 없음.
3. 아이디 입력을 비워 로그인 시도 → 필수 입력 안내.
4. 아이디 first.owner, 잘못된 비밀번호로 로그인 시도 → 일반 인증 실패 메시지, 비밀번호만 초기화.
5. 비밀번호 표시 체크박스를 클릭하여 원문 표시/숨김 검증.
6. 정확한 아이디와 비밀번호 제출 → 대시보드 진입.
7. 로그아웃 → 로그인 폼 새로 생성, 두 입력창 비어 있음, 비밀번호 마스킹.
8. 프로그램 재실행 → 회원가입이 아닌 로그인 화면 표시, 기존 계정으로 로그인 가능.
9. 별도 임시 DB에서 기존 admin 계정 또는 STEP 18.4 이전 초기 설정 계정 호환 확인.
10. 별도 임시 DB에서 잘못된 인증을 5회 제출하면 기존 잠금 300초 적용 확인.
    동일 잠금 상태에서 다른 아이디 및 재실행으로도 해제되지 않음을 확인.
    실제 운영 DB에서 실패 제한 테스트는 하지 않습니다.

기존 운영 계정이 있는 경우 실제 DB 실행 명령은 종전과 같습니다. 예:

    python admin_gui.py --config .\cli_config.json

모든 인증 단계 및 Windows 실기 검증이 완료되기 전에 운영 DB에 임의의 테스트 계정을 생성하지 마세요.

## 자동 테스트

STEP 18.5 단일 테스트:

    python -m unittest discover -s tests -p "test_admin_login.py" -v

기존 인증 모듈 호환성 검사:

    python -m unittest discover -s tests -p "test_auth_service.py" -v
    python -m unittest discover -s tests -p "test_admin_registration.py" -v
    python -m unittest discover -s tests -p "test_admin_registration_gui.py" -v
    python -m unittest discover -s tests -p "test_auth_gui.py" -v

관리자 GUI 통합 테스트(Windows desktop 환경):

    python -m scripts.run_admin_gui_tests --require-gui

전체 회귀는 STEP 18.11에서 권장:

    python -m unittest discover -s tests -v

전용 테스트 34개 중 30개 통과, 4개 실제 Tk 디스플레이 없는 실행 환경으로 SKIP.
실 SQLite DB 및 기존 Service, 화면 생명주기 테스트 더블, 실제 입력/제출 핸들러를 검증했습니다.
실제 Tk 렌더링 및 Windows/EXE 실기 검증은 수행하지 못했습니다.

호환성 검사:
- 관리자 GUI 테스트 러너(18.1~18.5 관련 테스트 포함): 329개 발견, 259개 통과, 70개 SKIP.
- PasswordHasher 24/24, AuthService 26/26 통과.
- 합계 379개, 통과 309개, SKIP 70개, 실패/오류 0.
  전용 34개 테스트는 러너에 포함되므로 중복 합산하지 않았습니다.
- 전체 프로젝트 회귀 테스트는 이번 단계에서 실행하지 않았습니다.

## 파일 구성

    app/services/auth_service.py                  # 아이디/비밀번호 인증 및 정확한 계정 세션 연결
    app/gui/auth_controller.py                    # 로그인 및 보호 화면 이동
    app/gui/auth_views.py                         # 로그인 입력 폼 및 표시/숨김
    tests/test_admin_login.py                     # 신규 34개
    tests/test_admin_registration.py              # 등록한 사용자 ID 로그인 계약 반영
    tests/test_admin_registration_gui.py          # STEP 18.4 회원가입→새 로그인 계약 반영
    tests/test_auth_gui.py                        # 명시적 ID 입력
    tests/test_admin_integration.py               # 명시적 ID 입력
    STEP18_5_README.md
    STEP18_5_TEST_RESULTS.txt
    STEP18_5_COMPATIBILITY_RESULTS.txt

추천 커밋:

    feat(auth): implement username-password login and secure dashboard transition
