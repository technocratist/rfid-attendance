# STEP 24.1 PART 1 · 최저시급 관리 / SQLite v12

STEP 23 PART 7.1까지 적용한 프로젝트에 덮어쓰는 차분 패치입니다. DB, 개인정보, Windows 실행 파일을 포함하지 않습니다. 기존 프로젝트와 DB를 보관하고 적용하세요.

## 1. 적용 순서

1. 관리자 GUI, 직원 CLI·GUI, 별도 Worker 및 자동 재시작 프로그램을 정상 종료합니다. 프로젝트 루트에 ZIP을 폴더 구조대로 병합합니다.
2. 개발 DB부터 아래 순서대로 실행합니다. 명령이 실패하면 다음 단계로 진행하지 마세요. v10 이하는 먼저 STEP 23 PART 1을 적용해야 합니다.

```powershell
python -m scripts.migrate_payroll_policy --db data/attendance_dev_test.db --check
python -m scripts.migrate_payroll_policy --db data/attendance_dev_test.db --apply
python -m scripts.migrate_payroll_policy --db data/attendance_dev_test.db --check
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

첫 검사 결과는 schema=11, 적용 후에는 schema=12입니다. wage_rules는 최저시급 행 수입니다. --check는 읽기 전용입니다. --apply는 지정한 파일 하나만 변경합니다. v12에 다시 적용하면 ALREADY_MIGRATED로 종료합니다. --backup으로 새 .db 파일 경로를 정할 수 있습니다. 기본 백업은 같은 폴더의 *.pre_v12_날짜_식별자.db입니다. PRE_MIGRATION_BACKUP 경로를 보관하세요.

SQLite 백업 API로 WAL의 커밋된 변경도 포함합니다. 마이그레이션은 실행 잠금 및 BEGIN IMMEDIATE로 보호하며 무결성·외래키·구조·기존 시급·버전 이력을 검사합니다. 실패하면 전체 변경을 롤백합니다. 이미 생성한 백업은 삭제하지 않습니다. 원본 DB와 WAL 파일을 실행 중에 교체하지 마세요. 복구가 필요하면 모든 프로그램을 종료하고 독립 백업을 새 경로에 복사한 뒤 --check로 검사합니다. 이전 후 발생한 새 기록은 이전 백업에 없으므로 원본 덮어쓰기를 피하세요.

3. v12에서 직원용 CLI·GUI를 사용하려면 변경된 소스로 기존 Windows 빌드 절차를 다시 실행합니다. cli_config.json의 DB 경로와 지점·단말기 코드를 확인한 뒤 아래 명령으로 검사합니다. --check는 출퇴근을 기록하지 않습니다.

```powershell
.\cli_dist\cli.exe --config .\cli_config.json --check
$p = Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList '--config .\cli_config.json --check' -Wait -PassThru
$p.ExitCode
```

두 프로그램 모두 종료 코드 0을 확인합니다. 직원용 내장 Worker는 HID 모드 등 기존 시작 조건을 유지합니다. 관리자 GUI만 Python으로 시험한다면 EXE 재빌드는 뒤로 미뤄도 됩니다.

4. 개발 DB 검증과 직원용 빌드 준비 후 운영 전환 시에만 운영 DB를 별도로 처리합니다. 출퇴근이 없는 점검 시간에 진행합니다.

```powershell
python -m scripts.migrate_payroll_policy --db data/attendance.db --check
python -m scripts.migrate_payroll_policy --db data/attendance.db --apply
python -m scripts.migrate_payroll_policy --db data/attendance.db --check
```

## 2. 사용 및 수동 점검

- 급여 정책에서 오늘의 기준과 기간별 이력을 확인합니다. v11 이전 데이터는 시급·URL을 그대로 보존하고 공식 출처와 확인일을 입력하기 전까지 확인 필요로 표시합니다. 공식 고시의 진위나 금액을 프로그램이 검증하지 않습니다.
- 최고 관리자만 등록·변경할 수 있습니다. 일반 관리자는 조회만 가능합니다. 원화 기준으로 한 DB의 모든 지점에 공통 적용합니다. 감사 로그는 작업 관리자의 로그인 지점에 저장됩니다.
- 새 기간은 최저시급 등록을 사용합니다. 출처명, 공식 URL, 확인일, 금액, 변경 사유를 입력합니다. 날짜는 화면에서 마지막 날까지 포함하며 DB는 종료일 제외 방식입니다. 무기한의 내부 종료값은 9999-12-31입니다.
- 선택 정책 변경에서 시작일을 유지하면 정정 버전을 만듭니다. 기간 중간의 날짜로 변경하면 전날까지 기존 금액을 유지하고 변경일부터 새 정책을 등록합니다. 분할 시 기존 마지막 날은 유지하거나 연장합니다. 기간을 단축하려면 먼저 시작일을 유지한 채 마지막 날을 정정합니다.
- 이전 버전 포함을 선택하면 과거 정정 전 값을 포함한 읽기 전용 이력을 확인합니다. 감사 로그 → 급여 정책 · 최저시급에서 변경 전후, 처리 관리자, 사유와 시각을 확인합니다.
- 동일 기간 중복, 종료일 역전, 0원, 미래 확인일, 동시 수정, 급여 마감 기간 금액 변경은 차단합니다. 과거 급여를 바꾸지 않는 출처 확인과 마감 이후의 분할 변경은 허용합니다.
- 계약 시급 일괄 검토는 PART 2, 인센티브 설정은 PART 3, 예약 취소·통합 이력은 PART 4에서 진행합니다. 주휴수당·인센티브 실지급액은 계산하지 않습니다.

## 3. v12 구조

minimum_wages의 기존 ID·기간·중복 방지 트리거를 유지하고 출처, 확인일, 비고, 수정자·시각, 이전 정책 ID, 버전을 추가합니다. minimum_wage_versions는 정정 전후 버전을 보존합니다. 신규 빈 DB 전용 schema_v12.sql에는 최저시급을 미리 등록하지 않습니다. 이 SQL을 기존 DB에 실행하지 마세요.

incentive_policies는 지점별 적용 기간·금액·조건, attendance_incentives는 직원별 산정 결과와 버전, payroll_policy_snapshots는 급여 항목·수당별 정책 근거 보존을 위한 구조입니다. 이번 단계에서 해당 테이블은 비어 있습니다. 기존 weekly_allowances와 payroll_items, employment_terms 및 근태 원본은 유지합니다.

## 4. 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_minimum_wage.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

동봉 보고서는 Linux에서 별도 임시 DB로 모듈별 실행 및 관련 모듈 재실행 결과를 합산했습니다. Windows 화면·실물 RFID 리더기·PyInstaller 빌드는 현장 검증 대상입니다.
