# STEP 19.15 — Treeview 기반 엑셀형 전체 직원 명부

## 적용

STEP 19.14.2.10까지의 프로젝트 루트에 ZIP 내부 경로대로 덮어씁니다.
운영 DB, 개발용 DB, 기존 로그·백업·EXE는 ZIP에 포함하지 않습니다.
SQLite v7 유지(마이그레이션 없음), 신규 패키지 없음. 기존 v4~v7 관리자 DB와 호환합니다.

## 구현 내용

기존 "직원 관리" 화면을 확장합니다. 별도의 중복 명부 화면은 생성하지 않습니다.

17개 열: 사번 / 이름 / 전화번호 / 직책 / 소속 지점 / 재직 상태 / 계약 시급 /
계약 적용 상태 / 계약 시작일 / 계약 마지막 날 / 근무 유형 / 주 소정시간·일수·요일 /
근무 시간 / 휴게 구간 / 일 순근무·휴게 / 입사일 / 퇴직일.

- 기존 공통 DataTable의 Treeview, 가로·세로 Scrollbar, native 열 경계 드래그 사용.
- 열마다 초기·최소 너비를 설정하고 강제 열 축소 대신 가로 스크롤을 사용. 17개 열의 전체 폭이 메인 윈도우 최소 크기로 전파되지 않게 뷰포트 크기 분리.
- 교대 행 배경과 재직 상태 글자색 유지. 사번의 선행 0을 보존하고 시급은 천 단위 구분, 날짜는 ISO 형식으로 표시.
- 기존 50명 단위 페이지 이동, 검색 및 재직 상태 선택, 신규 직원 등록·수정·삭제·근로계약 관리 버튼 유지.
- 근로계약 관리에서 명부로 복귀하면 현재 계약 정보를 재조회. 신규 계약 등록, 정보 정정, 변경 및 갱신 결과를 반영.
- 마지막 날은 DB의 미포함 종료일에서 1일을 빼서 표시하고, 무기한 계약은 "종료일 없음"으로 표시.
- 현재 적용 계약이 없으면 "현재 적용 없음"과 대시(—), 구조상 중복 또는 잘못된 계약은 "검토 필요"와 대시로 표시. 미래/만료 계약이나 0원으로 대체하지 않음.
- 기존 미확정 근무조건을 임의로 보완하지 않음. 고정근무 상세 정보는 등록한 요일/시각만, 변동근무는 날짜별 일정 등록 현황(해당 계약 전체의 등록 일수)만 표시. 실제 또는 예정 월간 시간을 주 소정근로시간으로 환산하지 않음.
- 조회할 때마다 KST 기준일을 상단에 표시. 자정이 지나면 다시 조회하여 당일의 유효 계약 확인.
- 현재 직원 기본 정보와 계약 모두 인증된 DB 지점 내에서만 조회. 직원의 HR 소속 지점(4개 사업장)과 출퇴근 단말기 branch_id는 구분. 논리 삭제 직원은 명부에 표시하지 않음.
- 검색 기능 개선/검색 대상 선택은 19.16, 복합 필터는 19.17, 열별 정렬은 19.18, 상세 화면은 19.19에서 개발. 카드·수당·근태 정보 등은 해당 후속 단계에서 연동.

## 데이터 조회 구조

EmployeesPage → AdminApplication.employment_term_operation("roster")
→ EmploymentTermService.roster → 하나의 인증된 읽기 트랜잭션
→ EmployeeRepository.search + EmploymentTermRepository.applicable_many
→ EmployeeRosterPage → Treeview 셀 포맷.

기준일은 service에서 한 번만 결정합니다. 유효 조건은 시작일 포함, 종료일 미포함이며 입사일·퇴직일 판정 및 근로조건 검증은 기존 계약 상세와 동일한 공통 함수를 사용합니다.
해당 페이지의 후보 계약을 한 번에 조회하고, v7 날짜별 근무 계획도 계약 ID로 일괄 조회합니다(직원별 계약/자식 일정 반복 조회 방지).
기존 쓰기, AuditService, RFID 및 급여 로직 변경 없음.

## 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_employee_roster.py" -v
python -m unittest discover -s tests -p "test_admin_employee*.py" -v
python -m unittest discover -s tests -p "test_admin_employment*.py" -v
python -m unittest discover -s tests -p "test_admin_contract*.py" -v
python -m unittest discover -s tests -p "test_admin_variable_schedule.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

신규 전용 테스트 15개. 실제 Tkinter 위젯 테스트 2개는 디스플레이 없는 개발 환경에서 Skip됩니다.
자동 테스트는 독립적인 임시 DB를 사용하며 운영·개발 DB를 수정하지 않습니다.

## 수동 테스트

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

1. 로그인 후 직원 관리에서 17개 열 및 기본 정보(전화번호, 입/퇴사일 포함) 확인.
2. 적용 계약의 시급·계약 마지막 날·근무 유형 및 주·일 순근로시간을 계약 상세와 비교. 현재 계약 기준일은 상단에서 확인.
3. 오늘 적용되지 않는 미래/만료 계약에 대해 "현재 적용 없음" 및 시급 대시 표시 확인. 실제 근로계약이 아직 미확정이라면 해당 조건을 "미확정" 또는 "미등록"으로 표시.
4. 가로 스크롤을 오른쪽 끝까지 이동하여 입사일·퇴직일 확인. 스크롤 후 좌측으로 복귀.
5. 열 헤더 사이 경계를 마우스로 드래그하여 너비가 조절되는지 확인. 창 크기 축소/확대 시 명부가 잘리지 않고 스크롤되는지 확인.
6. 직원 수가 많은 경우 세로 스크롤, 페이지 이전/다음 및 전체 인원 수 확인.
7. 기존 등록·수정·삭제·근로계약 관리 버튼과 행 더블클릭 수정 동작 확인.
8. 현재 유효 계약을 정정하거나 새 적용 버전으로 변경한 뒤 "직원 목록"으로 복귀하여 시급·근무조건 변경 반영 확인.
9. 운영 DB 대신 개발용 DB에서만 수동으로 데이터를 변경하십시오.

## Commit

```powershell
git add app/models/employee_roster.py app/repositories/employment_term_repository.py app/services/employment_term_service.py app/gui/employee_roster.py app/gui/pages/employees.py app/gui/application.py tests/test_admin_employee_roster.py STEP19_15_README.md STEP19_15_TEST_RESULTS.txt
git commit -m "feat(employees): integrate current contracts into an Excel-style employee roster"
```
