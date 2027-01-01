# STEP 23 PART 1 · 근태 수정 서비스 및 SQLite v11

STEP 22-D PART 3 적용본에 덮어쓰는 소스 차등 패치입니다. DB 파일과 EXE는 포함하지 않습니다.
파이썬 소스와 DB 전환은 별개입니다. 근태 수정 화면은 PART 3에서 연결합니다.

## 적용 순서

1. 로컬 변경을 보관하고 프로젝트 루트에 app, scripts, tests 폴더를 병합합니다.
2. Windows PowerShell에서 프로젝트 루트로 이동한 뒤 기존 개발 환경으로 아래 테스트를 실행합니다.
3. 관리자 GUI, 직원용 CLI·GUI, 자동 재시작 프로세스와 DB 편집기를 종료합니다.
4. 개발 DB만 먼저 사전 검사하고 v10이면 적용합니다. v11이면 재적용할 필요가 없습니다.

~~~powershell
python -m unittest discover -s tests -p "test_admin_attendance_correction.py" -v
python -m scripts.migrate_attendance_corrections --db data/attendance_dev_test.db --check
if ($LASTEXITCODE -ne 0) { throw "개발 DB 검사 실패" }
python -m scripts.migrate_attendance_corrections --db data/attendance_dev_test.db --apply
if ($LASTEXITCODE -ne 0) { throw "개발 DB 전환 실패" }
python -m scripts.migrate_attendance_corrections --db data/attendance_dev_test.db --check
~~~

검사 성공 시 MIGRATION_CHECK_OK schema=11을 확인합니다. --check는 읽기 전용입니다.
--apply는 명시한 경로 한 개만 처리합니다. v9 이하는 기존 마이그레이션을 순서대로 적용해야 합니다.
기존 DB에 schema_v11.sql을 직접 실행하거나 PRAGMA user_version만 바꾸지 마세요.
schema_v11.sql은 빈 DB 전용입니다. 신규 DB와 마이그레이션의 v11 DDL은 동일하게 유지합니다.

### 백업·실패 처리

- DB 실행 잠금과 BEGIN IMMEDIATE를 획득하고 SQLite 백업 API로 WAL에 커밋된 내용을 포함한 독립 v10 백업을 만듭니다. 기본 경로는 원본 옆의 이름.pre_v11_시각_식별자.db입니다.
- --apply --backup 경로.db로 새 백업 경로를 지정할 수 있습니다. 기존 파일은 덮어쓰지 않습니다.
- 백업 검증, 스키마 변경, 버전 설정, 변경 후 무결성·외래키·필수 객체·근무 기록 건수 검사를 수행합니다. DDL 실패 시 원본 트랜잭션을 롤백하고 완료된 백업은 보존합니다.
- 실패 시 --check로 상태를 확인하세요. 기존 DB, -wal 및 -shm 파일을 임의로 삭제하지 마세요.
- 성공 후 구버전 복귀가 필요한 경우 쓰기를 중단하고 현재 자료를 별도 보존한 뒤 사전 백업을 새 경로에서 검증합니다. v11 전환 후 입력한 기록은 v10 백업에 포함되지 않습니다.
- 사전 백업에는 직원 정보가 들어 있습니다. 소스 저장소에 커밋하지 마세요.

### 실기 확인

~~~powershell
python -c "from app.infrastructure.cli_deployment import load_config; c=load_config('cli_config.json'); print(c.db,c.branch,c.device,c.mode)"
python attendance_gui_entry.py --config .\cli_config.json --check
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
~~~

직원용 설정이 같은 개발 DB, BR, 등록된 활성 단말기, HID 모드인지 확인합니다.
다른 PowerShell에서 직원용 프로그램 하나만 실행하세요. 실제 태그는 해당 DB에 기록됩니다.

~~~powershell
python attendance_gui.py --config .\cli_config.json
~~~

v10까지만 지원하는 EXE는 v11 DB 사용 전에 최신 소스로 재빌드해야 합니다.
Python 실행에는 재빌드가 필요 없습니다. 기존 v10 DB는 일반 업무에 계속 사용할 수 있습니다.

### 운영 전환

개발 환경 검증 후 실제 운영 DB 경로를 확인하고 v11 대응 프로그램 준비 및 관련 프로세스 종료 후 별도로 실행합니다.

~~~powershell
python -m scripts.migrate_attendance_corrections --db data/attendance.db --check
if ($LASTEXITCODE -ne 0) { throw "운영 DB 검사 실패" }
python -m scripts.migrate_attendance_corrections --db data/attendance.db --apply
if ($LASTEXITCODE -ne 0) { throw "운영 DB 전환 실패" }
python -m scripts.migrate_attendance_corrections --db data/attendance.db --check
~~~

## 서비스 호출 예시

인증을 마친 AdminSessionAccess 객체와 해당 지점의 실제 식별자를 사용합니다. 예시는 각각 독립적인 작업이며 호출 즉시 저장됩니다. 시각은 Unix 초, 근무일은 기존 KST 기준입니다.

~~~python
from app.services.attendance_correction_service import AttendanceCorrectionService
svc = AttendanceCorrectionService(access)
old = svc.get(record_id)
updated = svc.correct(old, end=checkout_epoch, reason="퇴근 시각 확인")
updated = svc.correct(updated, breaks=[(start1,end1),(start2,end2)], reason="실제 휴게 구간 확인")
print(updated.worked_seconds, svc.history(record_id))
~~~

| API | 용도 |
|---|---|
| create(employee_id, start, end, reason=...) | 수동 근무 전체 등록 |
| complete_missing_checkin(employee_id, start, checkout_event_id, reason=...) | 같은 직원의 미연결 HID REVIEW / NO_OPEN_SESSION 퇴근 태그를 연결해 출근 보완 |
| correct(old, start=..., end=..., reason=...) | 출근·퇴근 정정, 퇴근 누락 보완 |
| correct(old, breaks=[(시작,종료)], reason=...) | 전체 실제 휴게 구간 교체. 변경 전 내역 보존 |
| correct(old, breaks=[], reason=...) | 휴게 기록 삭제 후 미확인 처리 |
| correct(old, no_break=True, reason=...) | 기존 휴게 구간을 비우고 휴게 0초 명시 |
| mark_missing_checkout(old, reason=...) | 관리자가 OPEN을 과거 미퇴근 REVIEW로 분리. 종료 시각 추정 없음 |
| void(old, reason=...) | 원본을 보존하고 무효화 |
| get(record_id), history(record_id) | 현재 상태와 수정 이력 조회 |

수정 시 직전 조회 객체가 필요합니다. CorrectionConflict 발생 시 다시 조회하고 변경 내용을 검토합니다.
휴게 교체는 전체 목록을 받습니다. 기존 휴게 구간을 유지하려면 breaks를 생략합니다.
완료된 기록의 worked_seconds는 휴게 미확인 시 None입니다. STEP 21의 산술 집계와 급여 확정은 별도입니다.

## 설계 및 범위

- 기존 v10 고유 인덱스와 시간 중복 트리거 2개를 함께 갱신했습니다. missing_checkout=1로 명시한 과거 REVIEW에만 예외를 허용하고 확인된 출근 순간은 보호합니다. 퇴근 보완 시 전체 시간 충돌을 다시 검사합니다. 일반 미종료 REVIEW는 계속 차단합니다.
- 기존 행은 entry_source=LEGACY로 유지하며 원본 event_id 연결을 보존합니다. 신규 직원 태그는 RFID, 관리자 수동 등록은 MANUAL입니다. 지각·조퇴 시간은 초 단위로 저장합니다.
- 인증된 ADMIN 및 SUPER_ADMIN의 로그인 지점 범위만 허용합니다. 출퇴근·휴게의 전후 값은 attendance_corrections와 공통 AuditService에 같은 트랜잭션으로 저장합니다. 사유에 UID나 민감정보를 입력하지 마세요.
- 단일 기록 확정, 일별·주별 확정 및 FINAL 급여 잠금과 배분된 기록의 수정 차단을 적용합니다. 퇴직일 포함 재직 기간 기준이며 논리 삭제 직원 수정은 차단합니다. 주별 종료일과 급여 종료일은 미포함입니다.
- AttendanceReviewRepository는 후속 확정 서비스용 내부 API입니다. 관리 화면에서 직접 호출하지 마세요. 다음 근무일 자동 전환은 PART 2, 수정 화면은 PART 3, 휴가·실적 배분은 PART 4, 일·주 확정 절차와 감사 로그 화면은 PART 5, 알림 처리는 PART 6 범위입니다.

## 회귀 검사

~~~powershell
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
~~~

동봉 결과는 Linux에서 모듈별 별도 프로세스로 실행한 합계입니다. 기존 96개 모듈과 신규 v11 모듈을 포함하며 신규 테스트는 임시 DB를 사용합니다. Windows EXE, 실제 Tk 화면과 USB 리더기는 사용자 환경에서 확인해야 합니다.
