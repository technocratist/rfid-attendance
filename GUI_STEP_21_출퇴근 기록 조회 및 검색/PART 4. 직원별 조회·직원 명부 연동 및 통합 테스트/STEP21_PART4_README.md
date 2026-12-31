# STEP 21 PART 4 — 직원별 출퇴근 조회 · 직원 명부 연동 및 통합 테스트

적용 기준: STEP 21 PART 1~3 적용 완료 / SQLite v8.
이 ZIP은 변경 및 신규 파일만 제공하는 누적 패치입니다. 관리자 GUI를 정상 종료한 뒤 기존 프로젝트 루트에 폴더 구조대로 덮어쓰세요. 사용자 DB, 설정, 직원용 CLI/GUI EXE, 자동 실행 설정은 패치에 포함하지 않았습니다.

## 21.4 직원별 출퇴근 기록 조회

- 기존 관리자 출퇴근 기록 화면, 조회 Repository/Service 및 Tkinter Treeview를 재사용합니다.
- 고정 조회 범위는 직원 이름/사번 부분 일치가 아니라 DB 내부 employee_id입니다. 로그인한 관리자의 소속 DB 지점에서 실제 존재하는 직원만 조회합니다.
- 직원 고정 조회 상태에서는 이름·사번·소속지점 검색 입력을 비활성화하고 기간·근태 상태 검색을 제공합니다.
- 초기 진입은 전체 기간, 전체 근태 상태, 근무일 최신순입니다. 기간 선택/달력/이전·다음/오늘/상태/열 정렬/100건 페이지 이동을 유지합니다.
- 초기화 버튼은 고정 직원을 유지하면서 전체 기간으로 초기화합니다.
- 상단의 [직원 고정 해제]는 일반 근무 기록(오늘, 전체 직원)으로 복귀합니다.
- [직원 목록] 또는 사이드바로 다른 페이지에 이동하면 고정 조회와 결과 및 팝업을 제거합니다. 일반 출퇴근 기록 메뉴 재진입 시 직원 필터가 남지 않습니다.
- RFID 이벤트 탭도 동일 직원의 태그 당시 카드 할당 정보에 기반한 조회로 전환합니다(초기 전체 기간/전체 이벤트). 선택 근무 관련 이벤트는 해당 근무 기록과 명시적으로 연결된 원본 이벤트를 표시하므로 카드 할당이 없는 연결 이벤트도 포함하며, 관련 근무 범위 해제 시 직원 고정 상태로 돌아갑니다.
- 동일 이름, 서로 다른 사번의 직원 데이터 및 타 DB 지점 데이터가 혼합되지 않도록 정확한 식별자와 세션 권한을 Service에서 재검증합니다.
- 조회 조건에 맞는 기록이 없는 경우라도 고정 직원 이름과 전체 누적 집계가 나옵니다. 출퇴근 기록이 한 건도 없는 직원은 0건/0시간 표시.
- 기존 조회 모듈의 과거 퇴직·논리 삭제 직원 기록은 계속 보존/검색됩니다. 논리 삭제 직원은 원래 정책상 직원 명부에 나타나지 않습니다.

### 집계 기준

기존 PART 1의 AttendanceStatusPolicy 및 휴게시간 사전 집계 SQL을 그대로 사용합니다. 해당 직원 기간/상태 필터 결과의 통계와 전체 이력 통계를 하나의 읽기 전용 트랜잭션, 동일 기준시각으로 계산합니다.
- 현재 조건: 현재 지정된 기간/상태 등의 모든 결과에 대한 합계(페이지에 보이는 100건만 합산하지 않음).
- 전체 이력: 동일 employee_id의 전체 기간/상태, 페이지 제한 없이 정상 완료 기록의 체류시간에서 실제 등록된 휴게시간을 차감한 순근무시간 합계.
- 근무일수는 정상 완료 기록의 distinct 근무일을 집계하며, 같은 날짜에 복수 근무가 있어도 하루로 셉니다.
- 미퇴근, 장시간 미퇴근, 검토 필요, 무효 기록은 조회 건수와 상태에 포함하되 순근무시간 합산에서 제외합니다.
- 근태 확정 완료 기록 집계는 기존 조건 집계에 별도로 유지합니다.
- 자정 교차 근무는 DB에 저장된 work_date 기준이며 익일 퇴근 표시를 유지합니다.
- 누적 근무시간은 조회용 계산값이며 법정 소정근로시간이나 지급 확정 급여가 아닙니다. STEP 23에서 근태 확정, STEP 24~25에서 수당/급여 계산을 별도 수행합니다.

## 21.11 전체 직원 명부 연동

관리자 로그인 → [직원 관리] → 해당 직원 행 더블클릭 또는 [직원 상세] → [출퇴근 기록] 버튼.
기존 PageNavigator로 출퇴근 기록 화면으로 이동합니다. 대상 화면 최초 생성 및 캐시 재진입 모두 직원 요청을 먼저 적용하고 첫 조회부터 정확한 employee_id 범위를 사용합니다. 화면 이동 후/실패 시 일회성 이동 요청을 제거합니다.
최고 관리자/일반 관리자 모두 해당 지점 출퇴근 기록을 조회할 수 있고 PART 3의 UID 마스킹/원문 조회 권한은 그대로 유지합니다.

## DB/배포 변경

- SQLite user_version 8 유지. 스키마 마이그레이션 없음.
- 기존 직원용 CLI/GUI 입력/쓰기 Service 및 Repository, 자동 실행, PyInstaller 설정 변경 없음.
- 기존 운영 attendance.db 및 개발 attendance_dev_test.db 데이터 직접 변경 없음.
- 추가 런타임 패키지 없음. 기존 CLI Rich 13.9.4 설치 조건 유지.
- 현재 관리자 GUI는 Python 실행 버전을 패치 적용 후 실행. 직원용 EXE 재빌드 불필요.

## Windows 수동 테스트

기존 개발 DB를 사용합니다. 테스트 전에 관리자 GUI를 종료하고 DB의 정상 백업을 보관하세요.

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

| 번호 | 조작 | 기대 결과 |
|---|---|---|
| 01 | 최고 관리자 로그인 → 직원 관리 | 기존 명부 동작 |
| 02 | 직원 선택/더블클릭 → 직원 상세 → 출퇴근 기록 | 근무 기록 탭, 직원 고정 및 전체 기간 |
| 03 | 같은 이름 직원 2명이 있는 경우 각각 진입 | 선택한 employee_id 기록만 표시 |
| 04 | 기록 없는 직원 진입 | 0건 및 0시간, 직원 고정 유지 |
| 05 | 일/주/월/직접 지정 날짜 변경 | 현재 조건의 집계 갱신, 전체 누적 집계 유지 |
| 06 | 근태 상태 필터 및 열 정렬 | 해당 직원 범위 유지 |
| 07 | 100건 초과 페이지 이동 | 현재 조건 및 전체 누적 집계 불변 |
| 08 | 초기화 | 동일 직원, 전체 기간 및 상태 |
| 09 | 관련 이벤트 선택 | 명시적인 출퇴근/검토 이벤트, 상세 조회 가능 |
| 10 | RFID 이벤트 탭 및 관련 근무 범위 해제 | 동일 직원 태그 이력, UID 마스킹 |
| 11 | 최고 관리자 원문 보기 | 15초 후 또는 포커스 해제 시 숨김 |
| 12 | 직원 고정 해제 | 일반 출퇴근 기록(오늘, 전체 직원) |
| 13 | 직원 목록으로 복귀, 다른 직원 선택 | 이전 직원 범위 없음, 새 직원 정확히 조회 |
| 14 | 다른 메뉴로 이동 후 출퇴근 기록 | 이전 고정 직원 조건 남지 않음 |
| 15 | 일반 관리자 로그인 | 출퇴근 조회 가능, UID 원문 보기 불가 |
| 16 | 세션 만료 또는 로그아웃 | 팝업 닫힘 및 이전 조회 기록 삭제 |
| 17 | 기존 직원용 CLI/GUI 실행 | 기존 출퇴근 기록 처리 정상 |

세션 만료 시험:

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR --idle-timeout-seconds 10
```

실제 RFID 연동은 직원용 프로그램이 attendance_dev_test.db를 참조하도록 외부 설정 확인 후 테스트하세요. 실제 운영 DB에 시험 태그하지 않습니다. 자동 테스트는 모두 자체 임시 DB를 사용합니다.

## 21.12-B / 21.12-C 테스트 명령

```powershell
python -m unittest discover -s tests -p "test_admin_attendance_integration.py" -v
python -m unittest discover -s tests -p "test_admin_attendance*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

자동 검증의 상세 결과는 STEP21_PART4_TEST_RESULTS.txt를 확인하세요. Linux headless 환경에서는 실제 Tkinter 디스플레이 및 Windows 플랫폼 전용 테스트가 Skip될 수 있습니다. Windows에서 --require-gui를 실행하여 화면 검증을 완료하세요. 실제 USB HID 카드 리더기·빌드한 Windows EXE는 사용자의 운영 환경에서 검증합니다.

## Commit

```powershell
git add app/models/attendance_query.py app/repositories/attendance_query_repository.py app/services/attendance_query_service.py app/gui/attendance_table.py app/gui/attendance_event_table.py app/gui/pages/attendance.py app/gui/pages/attendance_events.py app/gui/pages/employees.py app/gui/pages/employment_terms.py app/gui/application.py tests/test_admin_attendance_integration.py STEP21_PART4_README.md STEP21_PART4_TEST_RESULTS.txt
git commit -m "feat(admin): integrate employee roster with scoped attendance history and lifetime statistics"
```
