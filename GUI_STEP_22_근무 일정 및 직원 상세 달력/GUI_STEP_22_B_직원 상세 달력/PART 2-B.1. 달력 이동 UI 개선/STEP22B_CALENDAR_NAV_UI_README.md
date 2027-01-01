# STEP 22-B — 달력 연월 이동 UI 개선

## 적용 방법
STEP 22-B PART 2-B 적용 후, ZIP의 app 및 tests 폴더를 프로젝트 루트에 덮어쓴다.
전체 근무 달력과 직원 상세 달력에서 공유하는 연월 이동 UI의 개선 패치이다.

## 변경 사항
- 이동 버튼 제거 및 이전 버튼을 연월 입력 뒤로 이동.
- 표시 순서: 연도 / 월 / 이전 / 다음 / 이번 달 (우측 새로고침 유지).
- 월 선택 즉시 조회, 연도는 Enter 또는 입력칸에서 포커스가 벗어날 때 적용.
- 변경된 연도 입력 상태에서 이전/다음 버튼을 누르면 입력한 연월을 기준으로 이동.
- 잘못되거나 지원 범위를 벗어나는 연월 입력에 대한 검증 유지.
- 동일 연도에서 입력칸을 벗어날 때 중복 조회 방지.
- 전체 달력과 직원 달력의 기존 검색 범위 및 권한 유지.

DB 스키마 변경 없음(v9 유지). 직원용 CLI/GUI 변경 없음.
관리자 GUI 소스 실행에는 EXE 재빌드 불필요.

## 테스트
```powershell
python -m unittest discover -s tests -p "test_admin_calendar_navigation_ui.py" -v
python -m unittest discover -s tests -p "test_admin_overall_schedule_calendar.py" -v
python -m unittest discover -s tests -p "test_admin_employee_schedule_calendar.py" -v
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

개발 환경 결과: 관련 테스트 총 41개, 통과 36, 실패/오류 0, Skip 5(그래픽 디스플레이 없음).
Windows에서 버튼 배치 및 실제 포커스 이동 수동 확인 필요.
전체 프로젝트 회귀 테스트는 별도 실행하지 않음.

## Commit
```powershell
git commit -m "fix(gui): streamline schedule calendar month navigation"
```
