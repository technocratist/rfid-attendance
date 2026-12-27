# STEP 17.2 — 공통 메인 윈도우 및 레이아웃 작성

## 기준 / 설치
STEP 17.1과 Windows 테스트 수정본(RFID_STEP17_1_WINDOWS_TEST_FIX)이 적용되고
사용자의 Windows 전체 테스트가 통과한 상태를 기준으로 합니다.

ZIP은 부분 업데이트입니다. 프로젝트 루트에 그대로 병합하세요.
이번 단계의 변경 대상은 관리자 GUI 및 신규 레이아웃 테스트뿐입니다.
출퇴근 CLI/직원용 GUI, 인증 Service, 기존 스키마, Repository, backup_service,
BackupWorker, Windows 자동 실행 파일 및 기존 테스트 수정본을 변경하지 않습니다.
운영 DB, 인증정보, 실제 설정 파일, 기존 EXE는 포함하지 않습니다.
추가 pip 의존성은 없습니다. Python 3.12+ 및 Tkinter 환경을 그대로 사용합니다.

## 실행 (PowerShell, 프로젝트 루트)
    .\.venv\Scripts\Activate.ps1
    python admin_gui.py --preview-layout

미리보기는 실제 관리자 프로그램과 동일한 MainLayout을 재사용합니다.
다만 로그인이나 실제 업무 화면 클래스 대신 독립적인 정적 안내 화면을
보여주므로 데이터베이스 파일이나 계정 초기화가 필요 없습니다.
좌측 메뉴를 선택하여 제목 및 안내 화면이 바뀌는지, 크기를 조절해도
헤더/상태 표시줄이 유지되는지 확인합니다. 미리보기의 닫기 버튼은
미리보기 실행을 종료합니다. 운영 화면의 인증 우회 옵션이 아닙니다.
--preview-layout은 --db, --config, --branch-code, --page와 결합할 수 없습니다.

기존 STEP 17.1 경로 확인:
    python admin_gui.py --list-pages
    python admin_gui.py --preview

실제 운영 관리자 진입점(이전 단일 비밀번호 프로토타입을 이미 초기 설정한 경우):
    python admin_gui.py --config .\cli_config.json
또는:
    python admin_gui.py --db .\data\attendance.db
신규 계정 등록/ID 로그인은 현재 로드맵에 따라 STEP 18에서 구현합니다.
이번 단계에서 운영 DB에 계정 초기화를 수행할 필요는 없습니다.

## 구성
    app/gui/
      application.py           # 기존 인증/페이지 캐시/화면 변경 흐름
      bootstrap.py             # --preview-layout 추가
      layout_metrics.py        # 화면 크기·최소 크기 정책(독립적으로 테스트)
      window_layout.py         # MainLayout: 공통 4개 영역
      layout_preview.py        # DB, 인증 및 업무 페이지와 분리된 미리보기
      theme.py                 # 기존 스타일 + 사이드바 스크롤바 스타일
      components/
        header.py              # 상단 제목/설명/기존 인증 제어 버튼
        sidebar.py             # 고정 폭 메뉴 + 스크롤 및 포커스 보정
        status_bar.py          # 하단 상태 및 상세 메시지
        widgets.py             # 기존 Label/Panel
    tests/test_admin_layout.py

기본 창 크기는 1180x700, 일반 환경의 기본 최소 크기는 920x600입니다.
실제 화면 크기 및 Tk 위젯의 요청 크기를 고려하여 초기값을 조정합니다.
OS 작업 표시줄/창 장식 여백을 보수적으로 확보하지만 Windows 멀티모니터별
실제 작업 영역을 직접 조회하는 구현은 아닙니다.

- 상단: 전체 너비 헤더, 프로그램명, 현재 페이지 제목 및 설명, 인증 제어 버튼
- 좌측: 기존 8개 메뉴, 업무/운영 그룹 유지, 선택 상태, 세로 스크롤 지원
- 중앙: 나머지 공간을 가변적으로 사용하는 독립적인 콘텐츠 영역
- 하단: 전체 너비 상태 표시줄, 인증 완료 또는 미리보기 상태 구분
- 작은 창 및 고해상도/DPI 환경을 고려하여 메뉴 폭을 실제 글자 크기로 산출
- 헤더 제목/설명 줄바꿈 및 메뉴 포커스 가시 영역 보정
- 마우스 휠 이벤트는 사이드바 위젯에만 등록; 전체 창에 bind_all 하지 않음
- 화면이 바뀌어도 공통 셸을 재생성하지 않음
- 기존 AdminApplication의 title_label, description_label, nav_buttons,
  password_button, logout_button, content, pages 인터페이스 보존

현재 업무 DB 상태, 근무 인원, 백업 상태, 시스템 시각을 실제 조회하지 않으며
가짜 정상 상태나 통계를 표시하지 않습니다. 화면 전환 세분화는 STEP 17.3,
공통 입력/테이블 디자인은 STEP 17.4, 홈 통계는 STEP 17.6,
실제 DB 및 시스템 상태 연동은 STEP 17.7에서 구현합니다.
아주 작은 화면/고 DPI 환경에서는 사이드바 스크롤을 사용할 수 있으며,
실제 Windows 디스플레이별 시각적 배치는 사용자 검증이 필요합니다.

## 테스트
    python -m unittest discover -s tests -p "test_admin_layout.py" -v
    python -m unittest discover -s tests -p "test_admin_gui.py" -v
    python -m unittest discover -s tests -p "test_gui_navigation.py" -v
    python -m unittest discover -s tests -v

신규 테스트는 총 19건입니다.
레이아웃 크기 정책, DB 미접속 미리보기, 스크롤/포커스 로직 및
실제 Tk 창 배치, 크기 변경, 헤더 핸들러, 상태 표시줄, 페이지 전환 등에
대해 검증합니다. 테스트 데이터만 사용합니다.

## Windows 수동 확인 항목
1. --preview-layout이 계정 설정 없이 실행되는지 확인합니다.
2. 상단 헤더/좌측 메뉴/중앙 콘텐츠/하단 상태 표시줄이 모두 표시되는지 확인합니다.
3. 직원 관리 → RFID 카드 관리 → 출퇴근 기록 → 홈으로 이동할 때
   현재 제목 및 활성 메뉴가 정상적으로 바뀌는지 확인합니다.
4. 크기를 최대화/복원 및 최소 허용 크기로 변경합니다.
   중앙 영역만 가변적으로 조정되고 메뉴/헤더/하단바가 유지되는지 확인합니다.
5. 메뉴가 화면 높이보다 긴 경우 휠/스크롤바로 마지막 메뉴까지 접근합니다.
6. 실제 운영 이전 인증 프로토타입을 이미 사용하는 경우에만 로그인 후
   동일한 레이아웃, 로그인/로그아웃 및 기존 비밀번호 변경 동작을 회귀 확인합니다.
7. 위 단위 테스트 및 전체 회귀 테스트를 실행합니다.


## 이 배포본의 검증 결과
검증 환경: Linux Python 3.12.16, Tk 9.0 설치, 그래픽 DISPLAY 없음.
- 신규 STEP 17.2 테스트: 총 19건, 11 통과, 실제 Tk 테스트 8 skip.
- 관리자 GUI, 인증, navigation, 백업 관련 회귀 포함: 총 124건,
  95 통과, 29 skip, 실패·오류 0건.
- 전체 회귀: 516건, 472 통과, 42 skip, 실패 1·오류 1.
  기존 Linux 환경의 Rich 미설치에 따른 test_rich_cli_output import 오류,
  test_packaged_cli self-test 실패가 그대로 재현됐습니다. 이전 STEP 17.1과
  동일한 환경 오류이며 본 변경 대상이 아닙니다. Windows 전체 합격을 아직
  주장하지 않습니다. 실제 Tk 창 표시와 배치는 사용자 Windows에서 확인해
  주세요. 기존 테스트는 삭제/무효화하지 않았습니다.

자세한 결과는 STEP17_2_TEST_RESULTS.txt, STEP17_2_FULL_TEST_RESULTS.txt 참조.
