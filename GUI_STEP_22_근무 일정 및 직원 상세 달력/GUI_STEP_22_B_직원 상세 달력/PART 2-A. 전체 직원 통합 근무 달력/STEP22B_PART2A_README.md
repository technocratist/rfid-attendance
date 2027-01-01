# STEP 22-B PART 2-A — 전체 직원 통합 근무 달력

## 적용 대상 및 범위
- STEP 22-A PART 1~3 및 STEP 22-B PART 1 적용 완료 소스.
- SQLite v9 그대로 유지. DB 마이그레이션, 운영 데이터 수정, EXE 재빌드 불필요.
- ZIP은 변경 파일만 포함하는 패치입니다. 프로젝트와 DB를 백업한 뒤 프로젝트 루트에 상대 경로 그대로 덮어씁니다.
- 기존 STEP 22-A의 일정 생성 Service, 미리보기, 일괄 생성 화면은 수정하지 않았습니다.

## 기능
| STEP | 내용 |
|---|---|
| 22.9-C | 근무 일정의 기본 화면을 42칸 월별 달력으로 변경 |
| 22.10-B | 이전/다음 월, 이번 달, 연도 및 월 직접 선택. 윤년/월말 보정 |
| 22.11-B | 예정 직원 고유 인원, 정상/대타 인원 및 미생성·검토·미지정 표시 |
| 22.11-C | 전체 소속, 기존 4개 인사 소속 지점, 미지정 필터 |
| 22.11-D | 이름·사번·직책 부분 일치 검색, 직책 선택 및 초기화 |
| 22.12-D | 선택 날짜 직원별 일정/근무 유형/휴게/순근무시간 |
| 22.12-E | 00:00~24:00 타임라인, 예정 인원선 및 실제 예정 근무구간(휴게 제외) 인원 범위 |
| 22.14-A | 기존 일괄 생성 화면을 일정 생성 관리 탭으로 분리 |
| 22.T-G1 | v9 데이터 조회, 핸들러 및 실제 Tk GUI 테스트 |

## 조회 정책
- PART 1 CalendarQueryService를 이용하며 로그인한 관리자의 DB 지점 범위가 적용됩니다. 4개 인사 소속 지점은 그 범위 안의 추가 필터입니다.
- 달력 인원수는 근무 시작일 기준으로 직원 중복을 제거합니다. 같은 직원이 여러 유형(정상/추가/대타)을 수행하면 유형별 인원에 각각 포함될 수 있습니다.
- 선택 날짜 명부에는 당일 시작 예정 일정의 전체 구간(익일 포함)을 표시하고 전날 시작한 근무의 당일 이월 구간도 별도 표시합니다. 이월 구간은 당일 시작일 통계에 다시 합산하지 않습니다.
- 타임라인은 선택한 날짜 KST 00:00~24:00에 해당하는 구간만 표시합니다. 알려진 휴게구간은 회색, 휴게 총량만 알려진 경우 노란색과 인원 범위로 표시합니다. 구간을 추정하지 않습니다.
- 예정 인원과 근무 인원은 실제 RFID 출퇴근 실적이 아닌 예정 일정에 따른 계산입니다.
- 계약이 있어도 실제 일정이 생성되지 않았다면 미생성으로 표시하며 예정 인원에 넣지 않습니다. 필요하면 일정 생성 관리 탭에서 미리보기 후 생성합니다.
- 취소/대체된 원래 구간은 PART 1의 유효 일정 계산을 따릅니다.
- 날짜 선택은 월별 조회 스냅샷 재사용, 검색/월 이동/새로고침/일정 생성 관리에서 돌아올 때 재조회합니다.
- 조회 조건 변경 시 이전 조회 데이터를 지우며 검색 또는 이동을 눌러 새 조회를 실행합니다. 세션 만료 및 화면 이탈 시 조회 데이터 삭제, 생성 미리보기 무효화, 대기 작업 중단.
- 좁은 창에서는 달력과 상세를 위아래로 표시하며 스크롤 사용. 넓은 창에서는 좌우 배치.
- 개인 상세 달력과 편집, 대타 등록은 다음 PART에서 구현합니다.

## 파일
- app/gui/application.py (라우트 및 인증된 조회 연결)
- app/gui/schedule_calendar_policy.py (표시용 순수 정책)
- app/gui/components/staffing_timeline.py (Canvas 그래프)
- app/gui/pages/overall_schedule_calendar.py (월별 달력)
- app/gui/pages/schedule_workspace.py (탭 전환)
- tests/test_admin_overall_schedule_calendar.py (전용 테스트)
- tests/test_admin_employment_term_gui.py (기존 시작 예정 확인 테스트를 열 순서가 아니라 status 열 ID로 검사; 서비스 동작 변경 없음)

## Windows 수동 테스트
프로젝트 루트 PowerShell:
```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```
1. 로그인 후 근무 일정 메뉴 진입 → 기본 탭 전체 근무 달력 표시, 오늘 선택.
2. 이전/다음 달, 이번 달, 연도/월 선택 → 날짜 보정, 42칸 갱신.
3. 4개 인사 소속 지점 선택, 이름/사번/직책 검색, 교차 필터/초기화.
4. 근무 날짜 클릭 → 명부와 타임라인 표시, 무근무일/미생성일 확인.
5. 근무 1명에 여러 일정이 있더라도 달력에는 한 명으로 집계되는지 확인.
6. 22:00~익일 02:00 일정 → 시작일 명부에 익일 표기, 다음 날짜 타임라인 00:00~02:00 표시.
7. 휴게 시각 등록된 일정 → 회색 구간 및 근무 인원 감소 확인.
8. 일정 생성 관리 → 기간 지정, 미리보기, 생성, 달력 복귀 → 갱신 확인.
9. 창 크기 조절, 스크롤과 메뉴 전환, 세션 만료 및 재로그인 확인.

## 자동 테스트
```powershell
python -m unittest discover -s tests -p "test_admin_overall_schedule_calendar.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```
이 패치의 자동 실행 결과는 STEP22B_PART2A_TEST_RESULTS.txt 참조.
Windows 실제 GUI 테스트 및 전체 회귀 테스트는 배포 전 별도로 수행하세요.

## Commit
```powershell
git add app/gui/application.py app/gui/schedule_calendar_policy.py app/gui/components/staffing_timeline.py app/gui/pages/overall_schedule_calendar.py app/gui/pages/schedule_workspace.py tests/test_admin_overall_schedule_calendar.py tests/test_admin_employment_term_gui.py STEP22B_PART2A_README.md STEP22B_PART2A_TEST_RESULTS.txt
git commit -m "feat(schedule): add overall monthly staffing calendar and daily timeline" -m "- Add month navigation, workplace and employee filters, daily roster and staffing timeline" -m "- Preserve existing schedule generation in a separate tab and verify read-only authenticated access"
```
