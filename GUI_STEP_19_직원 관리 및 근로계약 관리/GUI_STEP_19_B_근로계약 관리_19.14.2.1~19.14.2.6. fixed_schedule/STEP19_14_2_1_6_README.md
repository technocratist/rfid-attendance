# STEP 19.14.2.1~6 — 근로조건 고정근무 요일·시각 및 자동 계산

## 적용 범위

STEP 19.14.1 (통합 계약 변경·갱신 GUI) 위에 적용하는 증분 패치입니다. ZIP의 상대 경로대로 프로젝트 루트에 덮어씁니다. 기존 DB 파일, 설정, 로그, 백업, RFID 카드 기록은 ZIP에 포함하지 않았습니다. Python 추가 의존성 없음.

| STEP | 주요 구현 |
|---|---|
| 19.14.2.1 | SQLite v6 추가 컬럼 및 DB 제약 조건, 백업 후 명시적 마이그레이션 |
| 19.14.2.2 | 고정근무 예정 출퇴근 시작·종료 HH:MM 입력 |
| 19.14.2.3 | 고정근무 예정 휴게 시작·종료 HH:MM 입력, 휴게 없음 지원 |
| 19.14.2.4 | 월~일 체크박스, 주 근무일수 및 근무요일 자동 표시 |
| 19.14.2.5 | 총 체류 예정시간, 휴게시간, 일 순근로시간, 주 순근로시간 자동 계산 |
| 19.14.2.6 | 근무 종료 및 휴게구간의 익일 시각 해석, 유효성 검증 |

기존 화면 디자인과 [신규 계약], [정보 정정], [계약 변경·갱신] 통합 흐름을 유지합니다. 고정근무 섹션과 변동근무 계약 기준 섹션을 분리하여 표시합니다. 통상근로자 주 근무일수, 주 시작 요일, 주휴일은 별도 주간 산정 기준 섹션으로 유지합니다. 통상근로자 기준 근무일수는 직원 본인의 선택한 요일 개수와 자동으로 동일하게 만들지 않습니다.

**범위 제한:** 이번 단계는 고정근무에 선택된 모든 요일에 동일한 근무·휴게 구간 한 개를 적용하는 형태입니다. 요일별 다른 시간/복수 휴게구간, 날짜별 변동근무 달력은 후속 단계에서 확장합니다. 변동근무는 기존 계약상 주 시간·일수 입력을 유지하며 19.14.2.7을 구현하지 않았습니다. STEP 22의 실제 날짜별 일정 생성, STEP 24의 법정 수당 계산은 하지 않습니다. 실제 출퇴근/휴게 기록에는 영향이 없습니다.

## DB v6

employment_terms에 다음 다섯 nullable INTEGER 컬럼과 INSERT/UPDATE 검증 trigger 두 개를 추가합니다:

| 컬럼 | 의미 |
|---|---|
| work_weekday_mask | 월=bit0, 화=bit1, ... 일=bit6. 1~127 |
| work_start_minute | 근무일 자정 기준 시작 분(0~1439) |
| work_end_minute | 근무일 자정 기준 종료 분(익일 시 1440 이상) |
| break_start_minute | 근무일 자정 기준 휴게 시작 분 |
| break_end_minute | 근무일 자정 기준 휴게 종료 분 |

기존 daily_scheduled_seconds, daily_break_seconds, weekly_contract_seconds, weekly_contract_days는 기존 계산 모듈과 호환되도록 유지하되, 상세 시각이 설정된 계약에는 실제 입력값과 반드시 일치해야 합니다. 기존 v5 계약의 신규 컬럼은 모두 NULL. 기존 일·주 합계, 시급, 계약 기간, 인사·RFID·급여·감사 이력은 유지됩니다. 추정한 요일이나 시각을 삽입하지 않습니다. STEP 22는 고정근무 여부뿐 아니라 EmploymentTerm.has_schedule_details를 확인하여 상세 시각이 있는 계약만 자동 일정 생성에 사용해야 합니다. 기존 확정 급여의 계산에 영향을 주는 계약 변경 제한을 유지합니다.

예시: 월·목·금 10:00~17:00, 13:00~14:00 휴게 → mask=25, start=600, end=1020, break=780~840, 일 7시간/휴게 1시간/순 6시간/주 순 18시간.
22:00~06:00, 01:00~01:30 휴게 → start=1320, end=1800, break=1500~1530, 일 8시간/휴게 30분/순 7시간30분.
두 휴게 칸 모두 공란이면 휴게 0분(실제 법정 휴게시간 규정 검증은 후속 정책 단계). 근무 시작=종료(24시간/0시간 모호), 부분 휴게 입력, 근무 외 휴게, 전체 근무와 같은 휴게, 요일 미선택, 잘못된 시각은 저장 차단. 기존 v5의 주 소정근로시간 상한 40시간은 변경하지 않았으며, 초과 시 저장 차단. 이는 기존 DB 계약 필드의 제한이며 연장근무의 실제 기록 상한을 의미하지 않습니다.

## 적용 절차 (PowerShell / 프로젝트 루트)

1. 출퇴근 CLI/GUI 및 관리자 GUI를 모두 정상 종료하고 관련 Windows 자동 실행을 일시 중지합니다. 운영 DB 자동 백업/복구 작업 역시 종료합니다. ZIP 소스 적용.
2. 개발용 DB부터 마이그레이션합니다. 경로 변수 없이 프로젝트 루트 기준 실행:

```powershell
python -m scripts.migrate_contract_schedule --db data/attendance_dev_test.db --check
python -m scripts.migrate_contract_schedule --db data/attendance_dev_test.db --apply
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

--check는 읽기 전용입니다. --apply는 기존 v5 DB에서 독립적 .pre_v6_*.db 백업을 생성하고 무결성/외래키 확인, 원자적인 DDL과 버전 변경을 수행합니다. 실패 시 원 DB 스키마 롤백 및 백업 보존. 동일 파일에 재실행 시 ALREADY_MIGRATED. DB 파일이 없거나 v5보다 낮으면 중단합니다. 이전 단계 마이그레이션을 순서대로 적용하십시오. 실제 운영 DB를 개발 환경에서 수정하지 않았습니다.

3. 테스트 DB 검증 후 다른 테스트 DB(파일명 v4이더라도 실제 버전은 v5여야 함):

```powershell
python -m scripts.migrate_contract_schedule --db data/attendance_test_v4.db --check
python -m scripts.migrate_contract_schedule --db data/attendance_test_v4.db --apply
```

4. 운영 DB는 검증된 v6 호환 출퇴근 프로그램이 준비되었을 때만 적용합니다. 이전 EXE라도 소스 변경은 반영되지 않습니다. 운영 중인 기존 Windows GUI/CLI EXE는 새 소스로 재빌드해야 합니다. 자동실행 비활성화 후 종료, 사용 중인 기존 gui_dist 또는 cli_dist 디렉터리를 별도 보존 위치로 이동하고 해당 빌드 스크립트(windows/build_gui.ps1, windows/build_cli.ps1)를 실행합니다. GUI EXE는 기존 관리 스크립트의 --check 절차 또는 Start-Process -Wait -PassThru로 확인합니다. 데이터 DB 파일은 절대 배포폴더에서 덮어쓰지 마십시오. 새로운 EXE 경로 및 설정이 일치하는지 확인하고 먼저 테스트 DB로 검사합니다.

```powershell
python -m scripts.migrate_contract_schedule --db data/attendance.db --check
python -m scripts.migrate_contract_schedule --db data/attendance.db --apply
```

운영 DB 전환 후 새 EXE의 DB 연결 상태 확인 후 자동실행 재활성화. v5 백업으로 복구가 필요한 경우 운영 프로그램 전부 종료하고 현재 DB부터 별도로 백업한 뒤 운영 절차에 따른 복구/검증을 수행하십시오. WAL/SHM 파일을 임의 삭제하거나 기존 DB를 빈 schema_v6.sql로 재생성하지 마십시오.

## 수동 테스트

관리자 GUI → 직원 관리 → 직원 선택 → 근로계약 관리 → 신규 계약 또는 계약 변경·갱신

1. 고정근무 선택 → 월·목·금 → 10:00~17:00 → 13:00~14:00 입력 → 주 3일 · 월 / 목 / 금, 일 07:00, 휴게 01:00, 순 06:00, 주 순 18:00.
2. 화요일 추가 → 주 4일, 주 순 24:00 자동 산정. 통상근로자 주 근무일수는 독립적으로 유지.
3. 22:00~06:00 및 01:00~01:30 휴게 → 익일 시각 표시, 순 07:30/3일이면 22:30. 23:30~00:30 휴게도 자정 교차 지원.
4. 휴게 칸 둘 비우기 → 휴게 00:00. 한 칸만 입력, 잘못된 시각(24:00 등), 근무 구간 바깥 휴게, 시작=종료, 요일 미선택 → 저장 거부.
5. 변동근무로 유형 변경 → 계약 기준 요약 입력 화면 표시. 다시 고정근무로 바꾸면 미저장 요일/시각 유지. 날짜별 달력은 후속 범위.
6. 저장 후 정보 정정 또는 변경·갱신 폼에서 요일과 시각이 올바르게 복원되는지 확인.
7. 기존 v5 계약은 '기존 고정근무 요약' 표시; 요일/시간 등록 체크 후 명시적으로 입력. 미입력 상태에서 시급·기간 갱신 가능(기존 합계를 유지).
8. 변경과 갱신에서 이전 계약 이력, 시간/요일 변경 감사 로그와 확정 급여 보호 확인.
9. RFID 출근·퇴근, DB 연결 및 백업, 직원 정보 수정 기존 기능 점검.

## 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_contract_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_employment*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

## Commit

```powershell
git add app scripts tests STEP19_14_2_1_6_README.md STEP19_14_2_1_6_TEST_RESULTS.txt STEP19_14_2_1_6_FILES.txt STEP19_14_2_1_6_FROM_STEP19_14_1.patch
git commit -m "feat(employment): add fixed work schedules, break intervals and automatic hour calculation"
```
