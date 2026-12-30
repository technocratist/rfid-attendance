# STEP 19.14.2.7 — 고정근무 UI 개선 및 변동근무 달력

STEP 19.14.2.1~6 패치가 적용된 프로젝트 루트에 이 ZIP의 폴더 구조 그대로 덮어씁니다. 기존 DB, EXE, 설정, 로그, 백업 파일은 포함하지 않았습니다. 추가 Python 패키지 불필요.

## 화면

- 고정근무: 월~일 7개 토글 버튼, 선택 파랑/체크, 미선택 회색. 선택 일수·요일, 근무 시각 한 줄, 휴게 구간 한 줄, 일 총시간/휴게/일 순시간/주 순시간 2×2 표시.
- 변동근무: 일~토 월별 달력, 이전/다음 달, 지정 근무일 연두색, 미지정 회색, 선택일 파랑 테두리, 불완전/기간 밖 기존 일정 노란색. 달력 하단에서 근무일 지정과 근무·휴게 HH:MM 입력. 월간 근무일수·순근로시간 표시. 달이 바뀌어도 입력 초안은 유지되고 저장 시 일괄 반영.
- 계약 기간 밖 새로운 근무일 지정 차단. 새 계약 시작일에 해당하는 달 표시. 날짜별 근무는 계약상 미래 일정이므로 계약 기간 안의 미래 날짜는 선택 가능.
- 자정 교차 근무·휴게 지원. 휴게 없음은 양쪽 휴게 칸을 모두 비워 둡니다.
- 고정근무 일별 요일·시간이 동일한 경우의 기존 계산 및 v6 호환 유지.
- 통상근로자 주 근무일수 등 주간 산정 기준 별도 유지. 변동근무의 계약상 주 소정근로일수/시간은 선택 입력, 기존 값이 있는 경우 유지. 월간 예정 순시간을 주 소정근로시간으로 임의 환산하지 않습니다.
- 신규, 정보 정정, 계약 변경·갱신 공통 입력 화면에 적용. 계약 이력과 감사 로그 보존 및 확정 급여 기간에 영향을 주는 변경 제한 유지.

## DB v7

신규 `employment_variable_shifts` 테이블: term_id(계약 버전 FK), work_date(근무 시작 날짜), work_start_minute, work_end_minute, break_start_minute, break_end_minute. 계약별 한 날짜에 하나의 근무·휴게 구간을 저장합니다(최대 3660개 날짜/계약). 종료 및 휴게 시각은 익일로 넘어가면 1440 이상으로 저장됩니다. 계약 유형·기간, 날짜 중복, 근무/휴게 구간 유효성, 변동근무 사이 자정 교차 충돌에 대한 서비스 및 DB 검증. 기존 테이블의 컬럼 변경 없음, 기존 계약 날짜별 일정은 추측하지 않고 빈 목록 유지.

계약 변경·갱신으로 이전 적용 기간이 단축되면 이전 계약에 속하는 날짜는 유지하고 새 시작일 이후 일정은 새 계약에 입력한 일정으로 반영합니다. 이전 계약에 있었던 전체 원본은 감사 로그로 보존됩니다. 수정 화면에서 기간 밖으로 벗어난 편집한 날짜는 삭제하거나 기간을 조정해야 합니다. 신규 또는 정정은 잘못된 기간 밖 일정의 자동 삭제 금지. 감사 로그 상세는 최대 첫 100일 요약 표시, DB의 원본 스냅샷에는 전부 보존.

STEP 22에서 실제 날짜별 work_schedules와 연계·고정근무 요일별 서로 다른 시간/대타근무/복수 근무/복수 휴게 구간 및 전체 일정 간 충돌 검사 예정. 실제 출퇴근·휴게 기록 및 급여 계산 로직은 변경하지 않았습니다.

## 마이그레이션 절차 (Windows PowerShell, 프로젝트 루트)

1. 직원용 RFID CLI/GUI, 관리자 GUI, 자동 백업·복구, 자동 실행/재실행 감독 프로세스를 모두 중지. 기존 소스와 DB는 별도 안전한 곳에도 백업. ZIP의 상대 경로대로 덮어쓰기.
2. 개발 DB가 v6이면 아래 실행. 아직 v5라면 먼저 기존 STEP 19.14.2.1~6 패치의 `python -m scripts.migrate_contract_schedule --db data/attendance_dev_test.db --check` 후 `--apply`로 v6 적용. v7에는 v6 마이그레이션을 다시 실행하지 않음.

```powershell
python -m scripts.migrate_variable_schedule --db data/attendance_dev_test.db --check
python -m scripts.migrate_variable_schedule --db data/attendance_dev_test.db --apply
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

--check는 읽기 전용. --apply는 .pre_v7_*.db 독립 백업 생성 후 트랜잭션 안에서 스키마 변경·무결성 검사. 실패 시 롤백, 백업 보존. v7 재실행 시 ALREADY_MIGRATED. v6 이하의 이전 단계 마이그레이션을 건너뛰지 마십시오. schema_v7.sql은 신규 빈 DB 전용이며 기존 DB에 직접 실행하지 마십시오.

3. 개발용 Windows 테스트 통과 후 다른 DB도 각각 동일 절차(아직 v5라면 해당 파일의 migrate_contract_schedule을 먼저 실행).

```powershell
python -m scripts.migrate_variable_schedule --db data/attendance_test_v4.db --check
python -m scripts.migrate_variable_schedule --db data/attendance_test_v4.db --apply
python -m scripts.migrate_variable_schedule --db data/attendance.db --check
python -m scripts.migrate_variable_schedule --db data/attendance.db --apply
```

각 --check가 성공한 파일에만 --apply를 실행. 실제 운영 DB에는 개발 DB 검증과 기존 EXE 대체 준비가 끝난 후 적용. 기존 EXE는 빌드 당시에 알던 DB 스키마 버전에 한해서 실행됩니다. 운영용 직원 GUI/CLI EXE를 현재 소스로 재빌드하고, 외부 DB와 설정은 보존한 상태로 자동 실행 경로를 검증한 다음 운영 재개. 이전 EXE/DB 백업을 별도 위치에 보관. 실제 운영 DB 파일은 여기서 수정하지 않았습니다.

## 수동 테스트

1. 직원 관리 → 근로계약 → 신규 계약. 기간과 시급 입력. 고정근무 월·목·금 선택. 18:00~23:30 / 20:00~20:30 휴게 → 일 5시간30분, 휴게 30분, 일 순5시간, 주 순15시간. 요일 선택·해제 시 즉시 반영.
2. 변동근무로 전환. 2027-01-01~2027-03-31 계약. 1월 7일 선택 → 근무일 지정, 18:00~23:00, 20:00~20:30 휴게. 2월로 이동해 2월 1일 22:00~06:00, 01:00~01:30 지정. 각 월의 총시간 및 1월 복귀 후 입력 확인.
3. 날짜 선택 해제, 미완성 시각·휴게·전날 익일 근무와 시간 중복 시 저장 차단, 계약 밖 날짜 비활성화.
4. 저장 → 정보 정정으로 재조회. 일정 정상 복원, 감사 로그 확인. 계약 변경·갱신 시 과거 일정과 변경 이후 일정 분리 확인.
5. 실제 Tkinter UI의 크기·스크롤·키보드 및 마우스 조작 확인. Windows GUI의 네이티브 테두리/모서리가 첨부 시안과 다를 수 있음.
6. 기존 RFID 출퇴근 처리 및 DB 백업·복구 상태 테스트.

## 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_variable_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_contract_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_employment*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

## Commit

```powershell
git add app scripts tests STEP19_14_2_7_README.md STEP19_14_2_7_TEST_RESULTS.txt STEP19_14_2_7_FILES.txt
git commit -m "feat(employment): refine fixed shift controls and add variable schedule calendar"
```
