# STEP 21 PART 3 — 예외 이벤트 및 원본 RFID 이벤트 상세 조회

적용 기준: STEP 21 PART 1 및 PART 2 적용 완료 / SQLite v8.
이 ZIP은 변경 및 신규 소스 파일만 제공하는 누적 패치입니다. 프로젝트 루트에 폴더 구조대로 덮어씁니다.
기존 운영 DB와 개발 DB, 설정, 자동 실행 스크립트, EXE, 출퇴근 Service, Repository(쓰기용)는 수정하지 않습니다.
SQLite 마이그레이션과 추가 pip 설치, 직원용 프로그램 재빌드는 필요하지 않습니다.

## 개발 내용

- 21.8: 출퇴근 기록 메뉴 안에 [근무 기록]과 [RFID 이벤트] 두 탭 구성. 데이터 소스를 분리합니다.
- RFID 이벤트 기본 조회는 오늘(KST), 전체 예외입니다. 전체 이벤트는 정상 CHECK_IN / CHECK_OUT을 포함합니다.
- 태그 기간(달력 및 직접 입력, 미래일 비활성), 결과, 사유, 직원명/사번, 인사 소속 지점, 시각 신뢰, 검토 이력 유무, 입력 유형 복합 필터. 조회 버튼으로 적용합니다. 전체 기간 버튼과 초기화 버튼이 있습니다.
- 미등록, 미할당, 비활성, 분실, 파손, 불량, 중복 태그, 잘못된 입력, 관리자 검토 요청을 기존 DB의 outcome/reason 조합으로 표시합니다.
- 조회 건수, DB 단위 정렬, 100개 단위 페이지, 가로/세로 스크롤, 열 너비 조절, 상태별 색상.
- 정상 이벤트 녹색, 중복/검토 필요 주황 계열, 사용 불가/미등록/입력 오류/시각 이상 붉은 계열. 시각 이상(SUSPECT)이 우선합니다.
- 21.9-C: 근무 기록 선택 → 상단 관련 이벤트 버튼. 연결된 이벤트만 전체 기간으로 조회(출근·퇴근 원본 및 검토 이력으로 명시적으로 연결된 이벤트). 검토 이력 건수와 실제 검토 기록을 별도로 표시합니다. 범위 해제 시 일반 예외 조회로 복귀합니다.
- 21.10: 이벤트 선택 후 [이벤트 상세] 또는 행 더블클릭. UUID, 마스킹 UID, 태그/저장 시각(KST), 지점·단말기, 입력 유형, 처리 결과, 표준 처리 사유, 시각 신뢰, 당시 할당 직원, 직접 출퇴근 레코드 UUID, 명시적으로 연결된 근태 기록과 검토 이력 제공.
- 실제 연결 기록은 최대 100건, 검토 이력은 최근 100건까지 상세 화면에 표시하고 전체 연결/이력 건수는 별도 표기합니다. 검토 이력 유무와 실제 검토 완료 여부는 다릅니다.
- 기존 STEP 21 PART 1의 UID 권한 검사 재사용 및 UI 권한 적용.
- 목록과 기본 상세는 모든 관리자에게 마스킹 UID만 제공합니다. 최고 관리자만 [UID 원문 보기]로 원본 입력(raw_uid) 및 정규화 UID를 조회할 수 있습니다. 15초 후, 숨기기 클릭, 포커스 해제, 화면 전환, 필터 변경 및 팝업 종료 시 원문을 제거합니다. 비정상적으로 긴 원본은 256자까지만 보여 주며 제어문자를 이스케이프합니다.
- 인증 세션, 지점 범위 검사 및 권한은 Service의 읽기 전용 트랜잭션에서 다시 검사합니다. 로그아웃/세션 만료 시 보호 화면이 닫히고 캐시를 삭제합니다.
- 예외 중 직원 미확인 행도 LEFT JOIN으로 보존. 카드 재할당 시 이벤트 당시 할당 기록을 참조합니다. 소속 지점 명칭은 현재 인사 정보입니다.

## DB 및 권한

PRAGMA user_version = 8 유지. 새 테이블, 컬럼, 인덱스, 마이그레이션 없음.
기존 attendance_events, attendance_records, attendance_event_reviews, break_records, v_attendance_summary, branches/devices, employees, card_assignments 사용.
조회 과정에서 근태/원본 RFID 이벤트/검토 이력을 변경하지 않습니다.
원문 UID는 목록/일반 상세 DTO·로그에 추가하지 않습니다. 원문 조회 자체를 별도 감사 이벤트로 저장하는 기능은 이번 읽기 전용 범위에 포함하지 않았습니다.
임의의 실패 사유 자유 텍스트 및 관리자 검토 자유 텍스트는 개인정보 노출을 막기 위해 표시하지 않습니다. 표준 사유 코드만 표시합니다.
검토 이력의 존재로 사건 해결 여부를 추정하거나 직원·시간 근접성으로 관련 기록을 자동 연결하지 않습니다.
신규 근태 기록 수정, 검토 완료 처리, 누락 보완 기능은 STEP 23에서 개발합니다.

## 적용 및 수동 검증 (Windows PowerShell)

프로젝트 루트에서 기존 관리자 GUI를 정상 종료한 후 패치를 적용합니다.
운영 DB가 아닌 기존 attendance_dev_test.db를 사용합니다. 별도 테스트 DB를 수동 생성할 필요가 없습니다.
DB 백업을 별도로 보관하는 것을 권장합니다. 스키마 확인:

```powershell
python -c "from app.database.connection import get_connection; c=get_connection('data/attendance_dev_test.db',read_only=True); print(c.execute('PRAGMA user_version').fetchone()[0]); c.close()"
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

1. 최고 관리자 로그인 → 출퇴근 기록 → RFID 이벤트. 초기에는 오늘의 전체 예외.
2. [전체 기간] → 기존 예외 및 과거 이벤트 조회. 예외가 없으면 0건.
3. 처리 결과 및 사유를 각각 선택하고 조회. 등록/할당되지 않은 카드 등 직원 FK가 없는 이벤트도 전체 조건에서 표시.
4. 기간 달력에서 오늘 이후 날짜 비활성화 확인. 시작일 > 종료일 직접 입력 시 조회 차단.
5. 전체 이벤트 선택 → 정상 출근/퇴근 포함. 헤더 클릭 정렬 및 결과 건수/이전·다음 페이지 확인.
6. 이벤트 행 선택 → 상세. 원본 UUID, 마스킹 UID, 단말기, 처리 결과, 사유, 시각 신뢰 상태 확인.
7. 최고 관리자 [UID 원문 보기] 클릭 → 15초 이후 원문 숨김. 숨기기/다른 창 포커스 이동도 확인.
8. 일반 관리자로 재로그인 → 상세 원문 보기 버튼 없음, 목록/상세 UID 마스킹 유지.
9. 근무 기록 탭에서 기록 선택 → 관련 이벤트. 직접 출근/퇴근 이벤트와 저장된 검토 링크만 조회. 익일 퇴근도 포함. 범위 해제 확인.
10. 상세 팝업을 열고 홈으로 이동 또는 로그아웃 → 팝업 닫힘.
11. 유휴 세션 시험(10초): `python admin_gui.py --db data/attendance_dev_test.db --branch-code BR --idle-timeout-seconds 10` 로그인 후 상세 열고 미사용 → 로그인 복귀, 상세 종료.
12. 데이터 조회 전후 기존 출퇴근 기록이 변경되지 않는지 확인.

실제 RFID 장치로 테스트 DB에 신규 이벤트를 생성하는 경우 직원용 CLI/GUI의 외부 설정이 attendance_dev_test.db를 지정하는지 확인하세요. 실제 운영 DB에는 시험 태그를 하지 않습니다. PART 3에서 직원용 CLI/GUI 새 빌드는 필요하지 않습니다.

## 자동 검증

```powershell
python -m unittest discover -s tests -p "test_admin_attendance_event_detail.py" -v
python -m unittest discover -s tests -p "test_admin_attendance_query.py" -v
python -m unittest discover -s tests -p "test_admin_attendance_table_gui.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

자동 테스트는 임시 v8 DB를 생성하므로 사용자 개발 DB를 수정하지 않습니다.
제공된 테스트 결과는 실행 환경에서 확인한 부분 회귀 테스트입니다. 그래픽 디스플레이가 없어 실제 Tk 창 검증은 Skip되었고, Windows/HID 검증은 사용자의 수동 테스트가 필요합니다. 전체 관리자 GUI 및 전체 프로젝트 회귀는 이 환경에서 실행하지 않았습니다(STEP 21 PART 4 최종 통합 검증 예정).

## Commit

```powershell
git add app/models/attendance_query.py app/repositories/attendance_query_repository.py app/repositories/attendance_event_query_repository.py app/services/attendance_query_policy.py app/services/attendance_query_service.py app/gui/attendance_event_table.py app/gui/pages/attendance_events.py app/gui/pages/attendance.py app/gui/application.py tests/test_admin_attendance_event_detail.py STEP21_PART3_README.md STEP21_PART3_TEST_RESULTS.txt
git commit -m "feat(admin): add RFID event search, related attendance and protected event details"
```
