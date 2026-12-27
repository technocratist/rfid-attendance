# STEP 17.3 — 사이드바 메뉴 및 화면 전환 기능

## 적용 방법
STEP 17.2 공통 레이아웃 및 STEP 17.1 Windows 테스트 수정본을 적용한
프로젝트 루트에 ZIP 파일의 내용물을 그대로 병합합니다.
전체 프로젝트가 아니므로 기존 파일과 폴더를 삭제하지 마세요.
이번 변경에는 관리자 GUI 및 관련 테스트만 포함됩니다.
운영 DB, 실사용 설정, RFID 카드 데이터, EXE, 가상환경은 포함하지 않습니다.

- 신규 pip 패키지 없음
- SQLite 스키마/마이그레이션 변경 없음
- 출퇴근 Service/Repository, 기존 직원용 GUI/CLI, 자동 백업/복구,
  Windows 자동 실행 및 인증 Service 변경 없음
- 기존 관리자 인증 프로토타입의 접근 제어를 유지합니다.
  최초 관리자 회원가입과 아이디/비밀번호 로그인은 STEP 18에서 개발합니다.

## 실행 (PowerShell, 프로젝트 루트)

    python admin_gui.py --preview-layout

DB/관리자 로그인 없이 10개 메뉴의 화면 이동을 시험할 수 있습니다.
실제 업무 화면이 아닌 독립적인 프리뷰이며, 인증 우회 옵션이 아닙니다.
기존 실행 옵션도 유지합니다.

    python admin_gui.py --list-pages
    python admin_gui.py --preview

기존 인증 프로토타입을 설정해 운영하는 환경에서만:

    python admin_gui.py --config .\cli_config.json
    python admin_gui.py --config .\cli_config.json --page attendance_review

--page는 정상 로그인 이후의 최초 화면을 지정합니다.
미리보기 모드와 DB/--page 옵션은 결합할 수 없습니다.

## 메뉴 및 화면 경로

| 그룹 | 표시명 | 경로 | 업무 개발 단계 |
| --- | --- | --- | --- |
| 업무 | 홈 | home | 17.6 |
| 업무 | 직원 관리 | employees | 19 |
| 업무 | RFID 카드 관리 | cards | 20 |
| 업무 | 출퇴근 기록 | attendance | 21 |
| 업무 | 근무 일정 | schedules | 22 |
| 업무 | 근태 관리 | attendance_review | 23 |
| 급여 | 급여 정책 | payroll_policy | 24 |
| 급여 | 급여 정산 | payroll | 25 |
| 운영 | 감사 로그 | audit | 26 |
| 운영 | 시스템 관리 | system | 26 |

기존 경로 8개를 유지하고 근태 관리/급여 정책 2개 경로를 추가합니다.
왼쪽 활성 메뉴는 기존 파란색 선택 스타일을 사용하고 상단 제목/설명은
현재 표시 중인 페이지로 갱신합니다. 키보드 포커스 이동 및 작은 창에서는
사이드바 스크롤로 모든 메뉴에 접근할 수 있습니다.

## 구조 및 화면 생명주기

    navigation.py          # 경로, 제목, 설명, 메뉴 그룹
    page_registry.py       # 실제 페이지 클래스 매핑
    page_navigator.py      # 독립 전환 제어, 캐시, 복구, 종료
    application.py         # 인증 검사 + 실제 페이지 연결
    layout_preview.py      # 동일 전환 제어 + DB 없는 프리뷰
    pages/base.py          # on_show / on_hide / on_close
    pages/attendance_review.py
    pages/payroll_policy.py

- 최초 진입 시 해당 화면만 생성합니다(lazy initialization).
- 다른 메뉴 이동 시 현재 페이지의 on_hide, 그리드 숨김을 수행합니다.
- 대상 페이지를 표시하고 on_show를 실행한 다음 제목/메뉴 선택을 업데이트합니다.
- 전환 완료 후 활성 경로를 변경합니다. 동일 경로 클릭은 화면 재생성 없이 무시합니다.
- 이미 생성한 페이지는 캐시되어 재방문 시 인스턴스를 재사용합니다.
- on_show: 재방문 시 데이터 갱신 및 화면 전용 작업 재개 용도로 사용합니다.
- on_hide: 화면 전용 타이머/작업 중지 용도로 사용합니다.
- on_close: 화면 소유 자원 해제 용도로 사용합니다. 로그아웃/종료 시
  생성된 화면에 대해 실행한 후 위젯을 파괴합니다.
- 현재 업무 페이지는 실제 DB 작업이나 화면별 비동기 작업을 수행하지 않습니다.
  후속 단계에서 추가되는 화면은 위 훅을 구현하고, 생성자에서도 실패 시
  자신이 획득한 비-위젯 자원을 정리해야 합니다.
- 훅은 동기식이며 중첩 이벤트 루프를 호출하지 않는 계약입니다.
  전환 중 중첩 화면 이동은 무시합니다.

## 실패 처리
등록되지 않은 경로는 기존 상태를 그대로 유지하고 KeyError를 발생시킵니다.
화면 생성 실패 시 기존 화면을 숨기지 않습니다.
화면 표시/라이프사이클/선택 표시 실패 시 실패 화면을 정리하고 이전 화면의
표시/제목/메뉴를 복구합니다. 실패한 대상 화면은 필요 시 재생성합니다.
일반적인 전환 실패는 하단에 안내하고, 복구 자체가 실패하면 캐시된 페이지를
정리한 후 실제 관리자 모드에서는 로그인 화면으로 돌아갑니다.
정리 훅 실패 시 다른 페이지들의 정리를 계속 시도하며 로그에 오류 타입만 기록합니다.
실제 운영 DB의 상태나 데이터 트랜잭션은 이 화면 전환 롤백의 대상이 아닙니다.
인증 서비스 검사 실패 시 기존 로그인 흐름으로 돌아갑니다.

## 테스트

    python -m unittest discover -s tests -p "test_page_navigator.py" -v
    python -m unittest discover -s tests -p "test_gui_navigation.py" -v
    python -m unittest discover -s tests -p "test_admin_*.py" -v
    python -m unittest discover -s tests -p "test_auth_*.py" -v
    python -m unittest discover -s tests -v

신규 단위/통합 테스트: headless 화면 생명주기 18건, 실제 Tk 창 회귀 테스트 4건.
기존 메뉴 열거/스크롤/최소 크기 검사도 10개 경로에 맞추어 수정했습니다.

### Windows 수동 검증
1. --list-pages가 10개 메뉴 경로를 출력하는지 확인합니다.
2. --preview-layout을 켜고 업무/급여/운영의 세 그룹을 확인합니다.
3. 모든 메뉴를 순서대로 클릭하며 활성 메뉴와 상단 제목이 일치하는지 확인합니다.
4. 동일 메뉴를 반복 클릭하거나 빠르게 여러 화면으로 이동해도 중복 창이 생기지 않는지 확인합니다.
5. 창 높이를 줄인 뒤 마우스 휠, 스크롤바, Tab 키로 마지막 메뉴까지 접근합니다.
6. 실제 기존 인증을 사용 중이면 로그인, 최초 화면 지정, 메뉴 이동과 로그아웃을 회귀 검증합니다.
7. 운영 DB는 건드리지 않고 위 전체 테스트를 실행합니다.

## 검증 결과
현재 실행 환경은 Linux이며 그래픽 DISPLAY가 없습니다. 실제 Windows 창,
한글 폰트 및 스크롤의 시각적 검증은 사용자 환경에서 수행해야 합니다.

- Python 3.12.16 / Tk 9.0 / SQLite 3.55.0
- 신규 headless 테스트: 18/18 통과
- 관리자 GUI/인증 관련 표적 테스트: 113건 중 80건 통과, 33건 건너뜀
- 전체 테스트: 538건 중 490건 통과, 46건 건너뜀, 실패 1건, 오류 1건
- 남은 두 문제: 기존 Rich 의존성 미설치 환경의
  test_rich_cli_output / test_self_test_works_without_config_or_external_db.
  STEP 17.2 동일 환경에서도 동일 테스트가 실패/오류였습니다.
- 실제 Tk 창 테스트 4건은 DISPLAY 없음으로 건너뜀.
  Windows에서 전체 테스트 및 수동 GUI 검증을 완료해야 합니다.

상세 결과 파일: STEP17_3_TEST_RESULTS.txt, STEP17_3_FULL_TEST_RESULTS.txt

## Git commit
    feat(admin-gui): implement grouped sidebar navigation and page lifecycle
