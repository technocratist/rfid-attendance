# STEP 17.1 — Tkinter 관리자 GUI 프로젝트 구조 정립

## 적용 기준 및 범위

기준은 사용자가 Windows 실제 RFID 하드웨어/EXE 테스트를 완료한 STEP 16.3.8입니다.
최신 작업본에 과거 STEP 17/18의 관리자 GUI와 단일 관리자 비밀번호 인증
프로토타입이 있어 이를 재사용했습니다. 이번 단계에서는 인증 방식을 변경하지
않습니다. 신규 아이디·비밀번호 회원가입 및 계정 관리 방식은 새 STEP 18에서
별도로 구현합니다.

ZIP은 기존 프로젝트 루트에 적용하는 부분 업데이트입니다. 기존 관리자 GUI를
설치하지 않은 환경에서도 동일하게 적용할 수 있도록 이전 인증 프로토타입의
필수 소스 및 테스트를 포함했습니다. 별도로 수정한 관리자 GUI 또는 인증 코드가
있다면 덮어쓰기 전 Git diff/백업을 확인하세요. 기존 출퇴근 CLI, 직원용 GUI,
AttendanceService, 기존 Repository, DB 스키마, 로그, 백업, Windows 자동 실행
및 EXE 파일은 변경하지 않았습니다. 운영 DB나 설정 파일은 ZIP에 포함하지 않습니다.

Python 3.12 이상 / Tkinter / SQLite 기존 환경을 유지하며 STEP 17.1 자체의
새로운 pip 의존성은 없습니다. 기존 Rich 의존성은 그대로 유지합니다.

## 변경 구조

    admin_gui.py
    app/
      gui/
        __init__.py
        bootstrap.py          # 실행 옵션, root 및 로그인 컨트롤러 생명주기
        context.py            # 설정 경로 및 인증 Service 조립
        navigation.py         # 기존 8개 경로 및 순수 NavigationModel
        page_registry.py      # 경로 → 화면 클래스 매핑 (생성은 화면 진입 시)
        application.py        # 기존 메인 레이아웃/화면 전환 골격 재사용
        preview.py            # DB/인증과 분리된 구조 미리보기
        styles.py             # 공통 색상 상수
        theme.py              # 기존 Tk/ttk 폰트 및 스타일
        components/
          __init__.py
          widgets.py          # 공통 Label/Panel
        pages/
          __init__.py
          base.py             # 기존 on_show/on_hide 화면 생명주기
          home.py
          employees.py
          cards.py
          attendance.py
          schedules.py
          payroll.py
          audit.py
          system.py
          placeholder.py
        auth_controller.py    # 기존 인증 게이트 유지, 동일 context 전달
        auth_views.py
      services/               # 기존 업무 Service 유지
      repositories/           # 기존 Repository 유지
      database/               # 기존 스키마/연결 모듈 유지
      employee_gui/           # 기존 직원용 GUI 유지
    tests/
      test_admin_structure.py

- GUI import 시 Tk root 및 SQLite 연결을 생성하지 않습니다.
- admin_gui.py는 bootstrap.main만 호출합니다.
- AdminSettings.from_options는 DB/지점 옵션 또는 기존 cli_config.json을
  해석합니다. --config 사용 시 그 파일에 정의된 DB/지점 및 상대경로 규칙을
  재사용하고 기존 설정 파일을 수정하지 않습니다.
- AdminContext는 실행 시 기존 AuthService를 조립합니다. DB 연결을 계속
  열어 두거나 출퇴근 프로세스의 실행 잠금을 취득하지 않습니다.
- 기존 AuthController가 인증 성공 후에만 AdminApplication을 생성합니다.
  로그인되지 않은 운영 DB에 대해 인증을 우회하는 옵션은 없습니다.
- 페이지마다 독립 클래스를 등록하고 진입 시 한 번 생성/캐시합니다.
  현 시점의 업무 화면은 기존 PlaceholderPage를 재사용하며 실제 직원 조회,
  수정 또는 동기화 작업을 실행하지 않습니다.
- theme.label/panel 및 색상 상수의 기존 import 경로도 호환됩니다.
- 이후 기능별 Service는 context/구성 루트에서 조립하고 기존 4인자
  page factory (parent, theme, spec, navigate)를 통해 명시적으로 주입합니다.
  GUI에서 직접 SQL을 실행하거나 독립적인 업무 규칙을 재구현하지 않습니다.
- 추후 전용 메뉴(급여 정책, 근태 확정 등) 세분화는 STEP 17.3 이후입니다.

## Windows 적용 및 테스트 (PowerShell)

1. 기존 프로젝트를 백업 또는 Git commit하고 ZIP을 프로젝트 루트에 풀어
   위 상대경로에 맞춰 병합합니다. data/ 및 cli_config.json을 변경하지 않습니다.
2. 프로젝트 루트의 기존 .venv를 활성화합니다.

    .\.venv\Scripts\Activate.ps1

3. Tkinter 환경 확인:

    python -m tkinter

4. 화면 경로 목록 (DB 사용하지 않음, Tk 설치/디스플레이 불필요):

    python admin_gui.py --list-pages

5. 구조 확인용 독립 화면:

    python admin_gui.py --preview

   STEP 17.1 구조 확인 제목, 등록된 8개 화면 경로 및 닫기 버튼을 확인합니다.
   이 모드는 실제 업무 화면 또는 로그인 우회가 아닙니다. DB 경로, 설정 파일,
   지점 및 페이지 옵션과 결합할 수 없으며 어떤 업무 데이터도 읽지 않습니다.

6. 이전 단일 비밀번호 프로토타입을 이미 초기 설정한 환경이라면
   기존 로그인 경로도 회귀 검증할 수 있습니다.

    python admin_gui.py --config .\cli_config.json

   또는 이미 존재하는 DB를 명시:

    python admin_gui.py --db .\data\attendance.db

   여러 지점이 등록된 DB이면 --branch-code BR-001과 같이 실제 지점 코드를
   지정합니다. --config가 지점을 결정하므로 --config와 --db/--branch-code는
   함께 사용하지 않습니다. 기존 --page 옵션도 로그인 성공 후에만 적용됩니다.

   이전 인증 프로토타입을 사용하지 않았던 환경에서는 초기 설정 필요 안내가
   나타날 수 있습니다. STEP 17.1을 위해 운영 DB에 관리자 계정을 강제로 만들거나
   기존 비밀번호를 변경할 필요는 없습니다. --preview로 구조만 검증하고,
   새 회원가입/ID 로그인 구현은 STEP 18에서 진행합니다.

## 테스트 코드

    python -m unittest discover -s tests -p "test_admin_structure.py" -v

기존 인증 및 관리자 GUI 회귀 테스트:

    python -m unittest discover -s tests -p "test_gui_navigation.py" -v
    python -m unittest discover -s tests -p "test_admin_gui.py" -v
    python -m unittest discover -s tests -p "test_auth_service.py" -v
    python -m unittest discover -s tests -p "test_auth_gui.py" -v

전체 회귀 테스트:

    python -m pip install -r requirements-step16.1.txt
    python -m unittest discover -s tests -v

검증 환경은 Linux, Python 3.12.16, Tk 9.0입니다.
신규/관리자 관련 72개 테스트: 51 통과, 21 skip (그래픽 DISPLAY 없음).
전체 테스트: 497건 실행 (461 통과, 34 skip, 실패 1, 오류 1).
실패/오류 두 건은 기존 Rich 패키지가 현재 실행 환경에 없어 발생했으며,
변경 전 STEP 16.3.8에서도 각각 동일하게 재현했습니다. 패키지 다운로드가
네트워크 타임아웃으로 실패하여 전체 테스트를 통과했다고 주장하지 않습니다.
Windows 환경의 실제 Tk 화면 테스트는 사용자 PC에서 추가 확인이 필요합니다.
STEP17_1_TEST_RESULTS.txt와 STEP17_1_FULL_TEST_RESULTS.txt 참조.

## 다음 STEP
17.2에서 공통 메인 윈도우, 상단 헤더, 좌측 사이드바, 중앙 콘텐츠 및 하단
상태 표시줄을 새 요구사항에 맞게 정비합니다. 기존 메인 화면 프로토타입은
이 단계에서 덮어쓰거나 불필요하게 리디자인하지 않습니다.
17.3 이후 화면 전환 세분화, 공통 스타일/팝업, 실제 대시보드 및 DB 상태 연동.
