# STEP 17.6 — 홈 대시보드 기본 화면

## 적용 방법

STEP 17.5까지 적용한 프로젝트 루트에 ZIP 내용물을 그대로 병합합니다.
이번 ZIP은 신규 및 변경 파일만 포함하는 부분 업데이트입니다.
운영 attendance.db, cli_config.json, EXE, 설치 패키지, 가상환경을 포함하지 않습니다.
Python/Tkinter/SQLite 외 신규 의존성은 없습니다.

기존 출퇴근 Service, 기존 Repository, 스키마/마이그레이션, RFID 입력·CLI·직원용 GUI,
Windows 자동 실행 및 백업/복구 코드는 변경하지 않습니다.
관리자 GUI 전용 DashboardRepository와 DashboardService를 추가합니다.
기존 인증과 10개 메뉴/화면 전환 흐름은 유지합니다.

## 실행

프로젝트 루트의 PowerShell에서 가상 데이터 미리보기:

    python admin_gui.py --preview-dashboard

이 모드는 독립적인 메인 레이아웃 미리보기이며 실제 관리자 Context,
인증 Service, SQLite 연결을 생성하지 않습니다. 가상 지점/샘플 숫자가 표시되고
홈의 업무 버튼은 기존 미리보기 페이지로 이동합니다. 샘플임을 화면에서 명시합니다.
--db, --config, --branch-code, --page 및 기존 다른 미리보기와 함께 사용할 수 없습니다.

기존 인증 프로토타입이 초기 설정된 실제 로컬 환경에서는:

    python admin_gui.py --config .\cli_config.json

또는:

    python admin_gui.py --db .\data\attendance.db --branch-code TEST-BR-001

지점 코드 및 경로는 자신의 기존 설정과 일치해야 합니다.
--config는 --db / --branch-code와 결합하지 않습니다.
지점이 하나이면 기존 AuthService의 자동 선택 규칙을 그대로 사용합니다.
기존 관리자 최초 설정 및 인증이 선행되어야 하며, 이번 변경은 회원가입이나 인증 정책
변경을 하지 않습니다. STEP 18에서 예정된 인증 개발은 별도입니다.

기존 --preview, --preview-layout, --preview-styles, --preview-dialogs, --list-pages도 유지합니다.

## 기능 및 집계 기준

대상 지점은 로그인 세션의 branch_id로 제한합니다.
KST의 당일 자정 이상, 다음 날 자정 미만의 반개방 구간을 사용하고,
현재 조회 시각 이후의 출퇴근 시각은 당일 인원 집계에서 제외합니다.
기존 출퇴근 Service의 Asia/Seoul 기준과 일치하며 OS의 로컬 시간대에 의존하지 않습니다.

| 카드 | 단위 | 집계 기준 |
|---|---|---|
| 전체 직원 수 | 명 | 해당 지점 employees 전체 등록 수(퇴사·비활성 포함), 활성 재직 수는 하단 별도 표시 |
| 금일 출근 인원 | 명 | VOID 제외 attendance_records의 당일 check_in_at이 조회 시각 이하인 고유 employee_id 수 |
| 금일 퇴근 인원 | 명 | VOID 제외 attendance_records의 당일 check_out_at이 조회 시각 이하인 고유 employee_id 수 |
| 현재 근무 인원 | 명 | OPEN 및 check_out_at NULL, check_in_at <= 조회시각, 경과시간 <= 기존 review_session_max_seconds인 고유 employee_id 수 |
| 검토 필요 기록 | 건 | REVIEW 상태 근무 기록 + 비정상 OPEN 기록 + 검토 이력이 없는 HID REVIEW 이벤트 수 |

활성 재직 수는 status ACTIVE이고 hired_on <= 오늘, resigned_on이 없거나 >= 오늘인
직원 수입니다. 한 사람이 오늘 여러 번 출퇴근해도 출근/퇴근 각각 1명만 집계합니다.
한 사람이 전날 출근 후 오늘 퇴근하면 오늘 퇴근 카드에 포함됩니다.
전날 출근하여 아직 퇴근하지 않은 정상 시간 범위의 야간근무는 현재 근무에 포함됩니다.
출퇴근 카드에는 실제 저장된 non-VOID 기록을 집계하는 것이며 급여 확정 또는
근태 확정을 의미하지 않습니다. REVIEW 상태의 저장된 근무 기록도 출퇴근 카드에 포함될 수 있습니다.

비정상 OPEN: 현재 시각보다 미래 출근이거나 경과시간이 기존 설정인
review_session_max_seconds보다 큰 미종료 OPEN입니다.
기존 스키마 초기값 57600초(16시간)를 사용하되 실제 DB 설정값을 읽습니다.
정상/비정상 기준은 기존 출퇴근 Service의 최대 세션 기준에 따른 참고용 표시이며
법정 근로시간 판단 또는 실제 재실 여부 판단이 아닙니다.
미종료 근무를 자동으로 퇴근 처리하거나 REVIEW로 변경하지 않습니다.

검토 필요는 당일만이 아닌 지점의 전체 후보 건수입니다.
REVIEW 근무 기록, 비정상 OPEN, attendance_event_reviews에 검토 이력이 없는
HID REVIEW 원본 이벤트를 각각 셉니다. MANUAL_TEST 및 DUPLICATE 등은 포함하지 않습니다.
NOTE를 포함하여 검토 이력이 하나라도 있으면 "검토 이력 없는 RFID 이벤트"에
포함되지 않습니다. 근무 기록과 원본 이벤트는 종류가 달라 동일 사건이 두 건으로
계수될 수 있으며 사람 수가 아닙니다. 실제 미해결/재검토/근태 확정 및 누락 판정 정책은
STEP 23에서 업무 명세에 따라 확장할 예정입니다. work_day_status 등은 아직 포함하지 않습니다.

## 조회 방식 및 화면 동작

- 홈 최초 진입, 다른 페이지에서 홈으로 복귀, 새로고침 클릭 때 조회.
- 하루 기준일·조회 시각·지점 코드/이름 표시.
- 조회마다 AuthService.require_session()으로 인증 후 해당 세션 지점만 조회.
- 기존 get_connection(read_only=True) 및 query_only, 짧은 읽기 트랜잭션을 사용.
- 한 읽기 스냅샷에서 세션 예외 설정 및 모든 집계 SELECT 실행.
- 연결을 즉시 닫으며 쓰기, 마이그레이션, 자동 백업, 근태 수정/확정 없음.
- 조회 성공 결과가 0일 때만 0 표시. 미연동/조회 실패/인증 실패 시 — 표시.
- 조회 실패에서 이전 숫자를 지우고 안전한 안내 문구 표시. 재시도 또는 인증 확인.
- 실제 관리자 앱에서 샘플 숫자 사용 금지. 인증 없는 Context 없는 테스트 생성에서도 —.
- 업무 바로가기: 직원 관리, RFID 카드 관리, 출퇴근 기록, 근태 관리, 감사 로그.
  해당 페이지 본격 기능의 개발 일정은 기존 로드맵대로 진행.

실시간 자동 갱신 또는 백그라운드 스레드는 추가하지 않았습니다. 수동 조회는
UI 스레드의 짧은 동기 조회이며 DB 잠금 및 기존 연결 타임아웃/Windows 재시도
정책 등에 따라 지연될 수 있습니다. STEP 17.7에서 시스템 상태/백업 상태 표시를
별도로 연결합니다. 운영 SQLite의 WAL/잠금 설정을 이번 단계에서 변경하지 않습니다.

## 구성

    app/models/dashboard.py                 # KST 기준일, DashboardSummary 스냅샷
    app/repositories/dashboard_repository.py # 지점별 SELECT 집계
    app/services/dashboard_service.py       # 인증/읽기 스냅샷/예외 처리
    app/gui/dashboard_view.py                # 카드 명세, 표시 형식, 샘플
    app/gui/pages/home.py                   # 실제 홈 대시보드
    app/gui/application.py                  # 인증된 Context에서 서비스 주입
    app/gui/layout_preview.py               # 가상 대시보드 미리보기
    app/gui/navigation.py                   # 홈 설명 수정
    app/gui/bootstrap.py                    # --preview-dashboard
    tests/test_admin_dashboard.py           # 신규 검증

## 테스트

    python -m unittest discover -s tests -p "test_admin_dashboard.py" -v
    python -m unittest discover -s tests -p "test_admin_*.py" -v
    python -m unittest discover -s tests -v

실제 테스트에서는 임시 SQLite DB를 생성해 기존 스키마를 적용하며 운영 DB에 접근하지 않습니다.
Windows 수동 확인:
1. --preview-dashboard 실행 후 가상 지점 24명 / 출근 12명 / 퇴근 4명 / 근무 8명 /
   검토 5건이 표시되고 샘플 DB 미접속 표시가 있는지 확인.
2. 모든 바로가기, 홈 복귀 및 새로고침 확인. 화면 크기를 변경하여 카드와 메뉴 잘림 확인.
3. 기존 인증 설정 완료 환경에서 실제 관리자 로그인 후 선택 지점의 요약 확인.
4. 직원용 GUI의 실제 출퇴근 처리 후 관리자 화면에서 새로고침하면 해당 기록 반영 확인.
5. 운영 DB 장애를 의도적으로 만들 필요는 없습니다. 별도의 테스트 DB를 사용하여
   조회 실패 시 이전 숫자나 가짜 0 대신 —가 표시되는지 확인.
6. Windows 고 DPI/작은 화면에서 카드 줄바꿈 및 버튼 접근 여부를 확인합니다.

## 검증 결과

- Linux / Python 3.12.16 / Tk 9.0 / SQLite 3.55.0
- 신규 25건: 22건 통과, 실제 Tk 창 테스트 3건은 DISPLAY 부재로 Skip.
- 전체 629건: 561건 통과 / 66건 Skip / 실패 1건 / 오류 1건.
- 남은 실패/오류는 STEP 17.5와 동일한 검증 환경 Rich 미설치의
  test_rich_cli_output, test_self_test_works_without_config_or_external_db입니다.
  기존 CLI 코드 및 테스트를 변경하지 않았습니다.
- Windows 실제 GUI 표시, 글꼴 및 배율은 사용자 환경 검증 필요.

상세 로그: STEP17_6_TEST_RESULTS.txt, STEP17_6_FULL_TEST_RESULTS.txt

Git commit:

    feat(admin-gui): add authenticated read-only home dashboard summary
