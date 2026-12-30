# STEP 19.14.2.7 후속 UI 수정

기존 RFID_STEP19_14_2_7_schedule_calendar.zip 적용 후, 이번 증분 ZIP의 폴더 구조 그대로 프로젝트 루트에 덮어씁니다.
기존 SQLite v7 유지. DB 마이그레이션, 프로그램 재패키징(소스 실행 기준), 신규 패키지 설치 불필요. 실제 DB/서비스/Repository/근무시간 계산 및 변동근무 달력 변경 없음.

- 근로계약 명부의 주 소정시간 / 일수·요일 컬럼 및 동일 포매터를 사용하는 현재 계약 요약: 예시 `19:30 / 3일 / 월·화·수`. 기존에 요일이 등록되지 않은 계약은 `34:00 / 4일` 등 기존 표현 유지. 미확정 값도 기존대로 표시.
- 고정근무 요일 토글 전용 글꼴 10pt → 14pt (기존 글꼴 계열/일반 굵기 유지), 실제 글꼴 linespace 기준 기존 2줄 버튼 높이의 약 150%가 되도록 수직 여백 조절. 선택/미선택 같은 스타일 크기, 기존 색상과 버튼 동작, 7열 균등 배치 유지.
- 고정근무 입력 폼 내부의 '주 n일 · 요일' 보조 안내 및 감사 로그 표시는 기존 형식 유지(근로계약 명부와 현재 계약 요약에만 새 형식 적용).

## 수동 확인

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

1. 직원 관리 → 근로계약 관리: 고정근무 상세 요일이 '시간 / 일수 / 월·화·수' 순으로 표시되는지 확인.
2. 신규 계약/정보 정정/계약 변경·갱신의 고정근무 선택 → 회색과 파란색 요일 버튼의 높이가 약 1.5배로 확대되었는지, 글씨 및 체크 표시가 커지고 높이가 같은지 확인.
3. 요일 선택/해제 후 합계 갱신과 기존 저장 및 조회 정상 작동 확인.
4. 변동근무 달력, 기존 요일 미등록 계약을 확인. Tkinter 폰트/테마/DPI에 따라 실제 픽셀 높이는 약간 다를 수 있음.

## 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_contract_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_styles.py" -v
python -m unittest discover -s tests -p "test_admin_variable_schedule.py" -v
```

```powershell
git add app/gui/employment_term_policy.py app/gui/style_catalog.py app/gui/styles.py tests/test_admin_contract_schedule.py tests/test_admin_styles.py STEP19_14_2_7_UI_FIX_README.md STEP19_14_2_7_UI_FIX_TEST_RESULTS.txt
git commit -m "fix(gui): clarify weekly contract labels and enlarge weekday controls"
```
