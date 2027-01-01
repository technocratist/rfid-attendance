# STEP 22-B PART 2-B — 직원 상세 달력

## 적용 대상
STEP 22-B PART 2-A까지 적용한 RFID_Attendance_Agent 프로젝트. ZIP의 상대 경로 그대로 프로젝트 루트에 덮어쓰기 전에 기존 소스와 DB를 백업하세요. 이 패치는 SQLite v9 조회 전용이며 스키마, 운영 DB, 직원용 CLI/GUI EXE, 외부 패키지는 변경하지 않습니다.

## 개발 항목
| STEP | 주요 내용 |
|---|---|
| 22.9-D (개인 달력) | 기존 42칸 월별 달력의 컨트롤과 반응형 레이아웃 재사용, 직원 식별값/직책/소속/재직 상태 및 계약 이력 |
| 22.10-C (개인 기간 이동) | 이전/다음 달, 이번 달, 연도와 월 직접 선택, 윤년 및 월말 보정 |
| 22.11-E (개인 상태) | 정상/추가/대타, 정기·지정 휴무, 계약·재직 기간 외, 취소, 대타 대체, 미생성/미지정/검토 |
| 22.12-F | 날짜별 예정 근무 구간, 휴게 구간, 체류/순근무시간, 익일 및 전일 이월 표시 |
| 22.12-G | 월별 근무일수·근무건수·체류·휴게·순근무·유형별 건수·검토 통계 |
| 22.14-B | 전체 직원 명부에서 선택 직원 상세 달력, 직원 상세 화면에서 직원 상세 달력, 돌아갈 때 검색·선택·페이지 복원 |
| 22.14-C | 통합 근무 달력 날짜 선택 후 근무자 행 더블클릭 또는 선택 직원 상세 달력 버튼, 기존 날짜에서 개인 달력 시작 |
| 22.T-G2 | 실제 v9 조회, 읽기 전용·권한·표시·콜백·GUI 통합 검증 |

## 사용 방법
- 직원 관리 > 직원 행 선택 > 직원 상세 달력
- 직원 관리 > 직원 상세 > 직원 상세 달력
- 근무 일정 > 전체 근무 달력 > 날짜 > 예정 근무자 행 더블클릭 또는 선택 직원 상세 달력
- 돌아가기 버튼은 진입한 화면으로 이동. 통합 달력의 월/일/필터 유지, 직원 명부 검색과 정렬·페이지 복원.
- 조회 실패 및 세션 만료 시 결과를 비우며 개인 달력을 닫거나 다른 메뉴로 이동할 때 자식 화면과 조회 스냅샷을 해제합니다.
- 개인 달력은 근무 시작일 기준. 전일 이월 구간은 달력 및 일자 상세·타임라인에 표시하되 선택일/월 통계에 다시 합산하지 않습니다.
- 한 번 읽은 월의 스냅샷으로 날짜를 선택하므로 날짜 클릭은 DB 재조회하지 않습니다. 월 이동·새로고침·화면 재진입은 DB 조회합니다.
- 조회 월과 겹치는 모든 계약의 시작일·종료일과 유형, 근로조건 확정 여부 표시. DB의 종료일 exclusive를 화면에서는 마지막 계약일 inclusive로 표시합니다.
- 계획된 일정이 없는 날을 결근으로 단정하지 않습니다. 미생성/미지정/계약 외 등을 구분합니다. 제외된 취소·대체 기록은 선택일 명부에 남기되 시간 집계에서는 제외합니다.
- 정해진 휴게 구간은 시간대별 표시, 구간이 불명확하면 확인 필요/구간 미상으로 표시합니다. 계산 결과를 추정하지 않습니다.
- 카드 태그 등 실제 근태와 비교, 일자별 일정 변경 및 대타 등록은 이후 단계입니다.

## 변경 파일
- app/gui/application.py
- app/gui/employee_calendar_policy.py (신규)
- app/gui/pages/employee_schedule_calendar.py (신규)
- app/gui/pages/overall_schedule_calendar.py
- app/gui/pages/schedule_workspace.py
- app/gui/pages/employees.py
- app/gui/pages/employment_terms.py
- tests/test_admin_employee_schedule_calendar.py (신규)

기존 조회 Service/Repository/DB의 트랜잭션과 권한 정책은 그대로 사용합니다. 최고 관리자와 일반 관리자 모두 로그인 지점 범위 안에서 직원 고유 ID로 조회합니다.

## Windows 수동 테스트
프로젝트 루트 PowerShell:
```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

1. 직원 명부에서 직원 선택 후 직원 상세 달력. 동일 이름의 직원이 있다면 사번과 직원 정보가 올바른지 확인.
2. 검색어/지점/직책/정렬/페이지 적용 후 달력에 진입하고 돌아오기. 이전 조건과 선택 복원 확인.
3. 직원 상세 화면의 직원 상세 달력 버튼을 클릭하고 돌아오기. 기존 직원 및 근로계약 명부 복원 확인.
4. 전체 근무 달력에서 날짜 선택 후 근무자 행 더블클릭. 해당 직원과 선택한 연월/일이 그대로 전달되는지 확인.
5. 개인 달력 이전/다음 달, 이번 달, 연도/월 선택, 월말 및 윤년 보정 확인.
6. 정상/추가/대타, 휴무, 계약 외, 취소, 미생성 및 검토 표시 확인. 같은 날 여러 일정은 날짜 클릭 시 전건 표시.
7. 22:00~익일 02:00 일정(특히 월말)을 확인. 다음 날짜 이월 구간 표시 및 중복 합산 방지.
8. 월 안에 계약이 두 건 이상 변경된 경우 맞는 적용 계약과 전체 계약 이력 확인.
9. 무계약 직원의 월간 예정 근무시간 0 및 계약 외 표시 확인.
10. 재로그인, 다른 페이지로 이동, 창 크기 조절 및 스크롤, 세션 만료 확인.

## 자동 테스트
```powershell
python -m unittest discover -s tests -p "test_admin_employee_schedule_calendar.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```
실제 실행 결과는 STEP22B_PART2B_TEST_RESULTS.txt 참조. 실제 Tk 화면 및 전체 회귀 검증은 Windows에서 수행해야 합니다.

## Commit
```powershell
git add .
git commit -m "feat(schedule): add employee monthly schedule calendar and roster navigation" -m "- Display employee contract periods, daily shift status and monthly planned work statistics" -m "- Open exact employee calendar from roster, employee detail and overall schedule calendar" -m "- Preserve source navigation state and read-only v9 authorization"
```
