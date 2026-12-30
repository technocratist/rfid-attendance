# STEP 19.14.2.8~9 — 계약 관리 통합 및 기존 계약 데이터 보존

전제: STEP 19.14.2.7 및 후속 UI 수정 ZIP 적용. 이번 증분 패치만 기존 프로젝트 루트에 경로대로 덮어씁니다. SQLite v7 유지, 추가 마이그레이션 없음. 기존 DB, 로그, 백업, EXE를 포함하거나 직접 수정하지 않습니다.

## 계약 관리 통합
- 신규 등록, 정보 정정, 조건 변경, 갱신에 동일한 고정/변동 근로조건 컴포넌트와 저장 경로 사용.
- 신규 등록은 새 계약, 정보 정정은 기존 계약의 오입력 수정. 조건 변경/갱신은 기존 적용 기간을 보존하고 새 계약 생성. 필요할 때 이전 계약 종료일만 조정.
- 고정근무 요일/시각/휴게 구간 및 합계, 변동근무 날짜별 근무·휴게 시각 유지. 계약 기간 밖 일정 검증, 자정 교차 근무, 이전 계약 이력, 감사 로그, 확정 급여 보호 및 트랜잭션 롤백 유지.
- 조건 변경과 갱신 전환 시 기존 공유 입력 및 각 모드의 기간 초안을 유지.
- 이전 계약에 주 소정근로시간·일수가 저장되어 있으면 고정→변동으로 변경할 때도 계약 기준 별도 입력을 기본 활성화. 관리자가 이를 명시적으로 끄고 저장할 경우 미지정 변경 안내. 월간 예정 근무시간을 주 소정근로시간으로 임의 환산하지 않음.

## 기존 v5 데이터 보존
- v5→v6→v7 마이그레이션은 기존 컬럼 값을 변경하지 않으며, 신규 상세 요일/시각은 NULL, 날짜별 일정은 비어 있음. v5 주/일/휴게 정보가 있으면 그대로 보존. 초 단위의 기존 합계도 유지.
- 기존 확정 고정근무 계약에 요일·시각이 없다면 기존 고정근무 요약으로 열림. '기존 계약에 정상 근무 요일·시각 등록' 체크를 직접 선택해야 상세 근무 요일과 시각을 입력할 수 있음.
- 기존 미확정 계약에만 드롭다운 '기존 근로조건 유지 (미확정)' 옵션 추가 및 기본 선택. 시급/기간만 수정할 때는 이전 근로조건 원본과 미확정 상태를 유지. 근무 유형을 명시적으로 선택하면 근로조건을 설정/확정 가능.
- 미확정 유지 옵션에서는 근로조건 편집 입력을 숨기거나 비활성화하여 무시되는 입력 방지. 신규 계약에는 해당 옵션 미제공.
- 실제 운영 DB에는 접근하지 않음. 이미 이전 단계에서 덮어쓴 과거 값은 이 패치로 소급 복원하지 않음. 기존 원본값 유지 테스트는 가상의 v5 DB 기준.

## 수동 테스트 (PowerShell)
```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```
1. 신규 고정근무 등록 후 다시 정보 정정에서 요일 및 시간 값 복원 확인.
2. 계약 변경·갱신에서 조건 변경일과 갱신 기간 설정, 선택했던 입력 상태 유지 확인.
3. 변동근무 날짜별 근무/휴게시간 수정, 조건 변경일 이전과 이후 일정 분리, 갱신 달력의 날짜별 일정 생성 확인.
4. 기존 v5 확정 계약의 요약 (요일·시각 미등록) 상태에서 시급만 변경 -> 기존 일/주/휴게 합계 및 미등록 요일·시각 유지 확인.
5. 기존 미확정 계약 열기 -> '기존 근로조건 유지 (미확정)' 상태에서 시급 또는 기간만 수정하고 원래 데이터 유지 확인. 구체적인 근무조건을 설정하려는 경우 근무 유형을 선택하여 직접 입력.
6. 고정→변동 선택 시 기존 주 소정근로시간·일수 입력이 기본 유지되고, 체크 해제 시 저장 확인 문구 표시.
7. 감사 로그/과거 계약 이력, 직원용 프로그램 호환 확인.

## 자동 테스트
```powershell
python -m unittest discover -s tests -p "test_admin_contract_integration_v7.py" -v
python -m unittest discover -s tests -p "test_admin_contract_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_variable_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_employment*.py" -v
python -m unittest discover -s tests -p "test_admin_styles.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

## Commit
```powershell
git add app/gui/employment_term_policy.py app/gui/pages/employment_terms.py tests/test_admin_contract_integration_v7.py tests/test_admin_contract_schedule.py STEP19_14_2_8_9_README.md STEP19_14_2_8_9_TEST_RESULTS.txt
git commit -m "feat(employment): integrate contract workflows and preserve legacy working conditions"
```
