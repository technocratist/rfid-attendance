# STEP 22-D PART 2.1 · 시간대별 근무 타임라인 우선 표시

STEP 22-D PART 2 적용 후 관리자 GUI를 닫고 프로젝트 루트에서 app과 tests를 병합합니다. DB와 직원용 EXE는 변경하지 않습니다.

전체 및 개인 달력에서 날짜 요약과 안내 바로 아래에 타임라인이 표시됩니다. 다음으로 근무 명부, 예정·실제 비교 순입니다. 기존 휴게 제외 인원 계산과 색상, 시간축은 유지됩니다. 최소 필요 인원 기준선은 추가하지 않았습니다.

```powershell
python -m unittest discover -s tests -p "test_admin_staffing_priority.py" -v
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

Windows에서 두 달력의 근무일과 빈 날짜를 번갈아 선택하세요. 명부·비교표보다 그래프가 먼저 나오는지, 아래로 스크롤한 뒤 다른 날짜를 선택하면 넓은 화면은 상단으로, 좁은 화면은 날짜 상세로 이동하는지 확인합니다.
