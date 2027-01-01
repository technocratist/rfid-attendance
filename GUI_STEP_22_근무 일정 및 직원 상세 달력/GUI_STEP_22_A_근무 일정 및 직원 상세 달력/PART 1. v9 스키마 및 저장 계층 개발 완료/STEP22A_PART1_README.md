# STEP 22-A PART 1 — v9 스키마 및 저장 계층

대상: STEP 21 PART 4.1 실시간 갱신, STEP 20.15 UID 권한 및 HOTFIX 1~3까지 반영한 프로젝트.
이 ZIP은 소스 변경분 패치이며 DB 파일, 운영 설정, EXE는 포함하지 않는다.
기존 직원용 출퇴근 처리 Service/Repository, DB 연결 및 WAL 정책은 수정하지 않는다.

## 1. 범위

| 항목 | 구현 |
|---|---|
| 22.1-A | 요일별 계약 시간표, 실제 예정 일정의 출처·계약·휴게 구간·revision, 대타 연결, 중복·겹침 제약, ix_event_reviews_record |
| 22.1-B | v8 전용 사전 검사, SQLite Backup API, 독립 백업 검증, 단일 트랜잭션, 롤백 |
| 22.1-C | 지원 버전 v1~v9, 각 기능의 최소 필요 버전 및 v9 구조 검사 |
| 22.2-A | EmploymentTermRepository의 신규 요일 시간표 등록/조회/갱신, 기존 계약 버전별 이력, 감사 로그 스냅샷 |
| 22.2-B | WorkScheduleRepository의 예정 일정 CRUD(삭제 대신 취소), 직원/기간/출처/계약 조회, 실제 시간 구간 충돌 조회, 대타 연결·취소 |
| 22.T-A | 신규 스키마, 마이그레이션, 데이터 보존, 롤백, 구간 충돌, 기존 업무 호환성, 성능 테스트 |

## 2. 실제 Windows 개발 DB에 적용

1. 기존 Git 작업을 정리하고 소스 패치를 프로젝트 루트에 폴더 구조 그대로 덮어쓴다.
2. **관리자 GUI, 직원용 CLI/GUI와 자동 재실행 supervisor 등 모든 DB 사용 프로그램을 정상 종료한다.** 자동 시작 작업이 프로그램을 다시 켜지 않도록 확인한다.
3. 아래 명령을 프로젝트 루트에서 실행한다. 별도의 $testDb 변수나 테스트 DB 생성이 필요하지 않다.

```powershell
python -m scripts.migrate_work_schedules --db data/attendance_dev_test.db --check
python -m scripts.migrate_work_schedules --db data/attendance_dev_test.db --apply
python -m scripts.migrate_work_schedules --db data/attendance_dev_test.db --check
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

첫 번째 check에서 schema=8, 적용 후 schema=9가 기대된다.
Apply가 성공하면 PRE_MIGRATION_BACKUP 경로를 출력한다. 기본 백업 파일명은
attendance_dev_test.pre_v9_<UTC시각>_<임의ID>.db이다. 경로를 직접 지정하려면
--backup 옵션을 사용한다. 기존 백업 덮어쓰기는 금지한다.
이미 v9인 경우 검증 후 ALREADY_MIGRATED를 출력한다.

**운영 DB는 지금 반드시 업데이트할 필요가 없다.**
PART 2~3과 전체 회귀 테스트가 끝나고 v9을 지원하는 운영용 EXE를 함께 배포할 때
다음 명령으로 별도 마이그레이션한다. v8을 대상으로만 실행한다.

```powershell
python -m scripts.migrate_work_schedules --db data/attendance.db --check
python -m scripts.migrate_work_schedules --db data/attendance.db --apply
python -m scripts.migrate_work_schedules --db data/attendance.db --check
```

attendance_test_v4.db 등 다른 DB도 실제 현재 버전을 먼저 확인하고 v8까지 순서대로 업데이트한 후 적용한다.
예전 v8까지만 지원하는 EXE를 v9 파일에 연결하면 시작 단계에서 거부될 수 있다.
운영 DB와 개발 DB를 서로 덮어쓰지 않는다. 운영 중인 DB에 마이그레이션을 적용하지 않는다.
기존 SQLite 스냅샷 백업도 별도로 보관한다.

사전 검사에서 기존 활성 일정이 겹치거나 일부 v9 객체가 이미 존재하면 자동 정리하지 않고 중단한다.
마이그레이션은 직원용 launcher lock을 공유하며 BEGIN IMMEDIATE로 다른 쓰기를 차단하지만,
관리자 GUI/외부 SQLite 도구 등 모든 읽기 프로그램까지 자동 종료하는 기능은 아니다.
실패하면 트랜잭션 롤백 및 v8 백업을 보존한다. 복구 필요 시 기존 STEP 14 안전 복구 절차를 이용하고
실행 중 DB 파일이나 WAL/SHM 파일을 직접 덮어쓰거나 삭제하지 않는다.

## 3. 저장 구조 및 정책

- work_schedule_templates: term_id + weekday(월=0, 일=6) 복합 PK.
  직원/계약 적용 기간은 기존 employment_terms FK로 연결한다. 시작/종료/휴게 구간은 분 단위이며
  익일 시각은 1440 이상으로 표현한다. 계약 기간은 기존 정책과 동일한 [시작일, 종료일 미포함)이다.
- 기존 v6 공통 요일/시간과 v7 변동근무 날짜별 데이터는 수정하지 않는다.
  기존 유효 고정 패턴은 EmploymentTerm.effective_weekday_templates로 투영하며,
  샘플 SQL 또는 v9 마이그레이션이 자동으로 신규 시간표를 생성하지 않는다.
  명시적 요일별 v9 시간표는 공통 시간표와 배타적이며 주 순근로 합계 및 일수는 계약 Repository/Service에서 검증한다.
  요일별 같은 계약 내부의 교차 자정 중복은 DB 트리거에서도 차단한다.
- work_schedules: 기존 테이블 필드 그대로 보존, term_id, source, break_start_at, break_end_at, revision 추가.
  기존 일정은 LEGACY/1 및 신규 nullable 필드 NULL을 유지한다.
  새 수동 일정은 MANUAL, 계약에서 생성되는 정상 근무는 GENERATED이다.
  work_date는 KST 출근 시작일, 실제 구간은 Unix epoch seconds, [시작, 종료) 방식.
  PLANNED 일정은 직원별 실제 시간 구간이 겹칠 수 없다. 인접 근무(앞 종료=뒤 시작)는 허용한다.
  CANCELLED 일정은 변경·삭제하지 않는다. 수정은 optimistic revision/원본 snapshot 기준이다.
- work_schedule_substitutions: 원래 CONTRACTED 일정과 다른 직원의 EXTRA 일정 연결.
  동일 지점, 실제 구간 내 대체, 중복 사용/중복 구간 방지, 연결 취소 관리자·시각 보존.
  연결 활성 상태에서 일정의 시간 및 상태 변경을 차단한다. 실제 대타 근무 업무는 STEP 22-C에서 완성한다.
- ix_event_reviews_record: 기존 STEP 21 쿼리 수정 없이 attendance_event_reviews(record_id) 검색 개선.
- 기존 DB에 새로 월별 근무일을 자동 생성하지 않는다. v8에 이미 저장된 데이터는 전부 보존한다.
- 감사 로그에는 계약별 명시적 요일 시간표와 일정/대타 변경 스냅샷에 필요한 필드를 추가했다.
  기존 감사 로그 화면의 요일별 표시와 전체 일정 업무별 감사 연동은 후속 단계에서 완성한다.
- 시급, 주휴수당, 인센티브, 급여 계산 규칙은 변경하지 않는다.

## 4. 코드 계층

- app/database/schema_v9.sql: 신규 **빈 DB** 초기화 전용.
- app/database/work_schedule_schema.py: additive DDL의 단일 정의.
- app/database/work_schedule_migration.py: 실제 v8→v9 마이그레이션.
- app/database/schema_versions.py: 지원 버전과 필수 객체 검증.
- app/models/work_schedule.py: WeekdayTemplate / WorkScheduleInput / WorkSchedule / ScheduleSubstitution.
- app/repositories/employment_term_repository.py: weekday_templates(), template_history(), 계약과 자식 시간표 원자적 저장.
- app/repositories/work_schedule_repository.py: get(), search(), conflicts(), insert(), update(), cancel(),
  link_substitution(), get_substitution(), substitutions(), cancel_substitution().
- app/services/weekday_template_policy.py: 기존 fixed_totals() 재사용, 요일별 구간/합계 검증.

WorkScheduleRepository는 내부 저장 계층이다. 직접 GUI 공개 API가 아니다.
PART 2 서비스는 AdminSessionAccess.authorized_connection(write=True), 공통 AuditService.track(),
확정 근태·급여·대타 보호 정책, 같은 트랜잭션을 사용해야 한다.
계약 변경으로 기존 예정 일정이 계약 기간 밖으로 밀려날 경우 DB가 거부하므로,
PART 2에서 변경 가능한 일정을 먼저 취소한 다음 계약 변경 및 안전한 재생성을 수행하게 된다.
이전 GUI는 요일별 v9 시간표 입력을 지원하지 않으므로 그런 계약을 공통 시간표로 덮어쓰지 않도록 변경을 차단한다.
GUI 입력/미리보기/일괄 생성은 PART 3에서 구현한다.

## 5. 테스트

```powershell
# STEP 22-A PART 1 신규 DB/저장/성능 테스트 (자동 생성 임시 DB만 이용)
python -m unittest discover -s tests -p "test_admin_work_schedule_storage.py" -v

# 관리자 GUI 통합
python -m scripts.run_admin_gui_tests --require-gui

# 전체 회귀 테스트 (순차 실행)
python -m unittest discover -s tests -v
```

성능 테스트는 60명 × 240일 = 14,400 출퇴근 기록, RFID 이벤트, 검토 이력 각 1건을
임시 v8 DB에 생성하여 12월 1,260건에 대해 모든 페이지/집계 결과를 비교한다.
v8 무인덱스 조회는 수십 초가 걸릴 수 있으므로 테스트를 충분히 기다린다.
v9 조회는 2초 이내라는 기준을 검증하며 실제 장치·Windows PC의 성능은 별도로 검증한다.
Windows에서는 기존 DB로 실행/로그인, 직원·계약·카드 관리/출퇴근 조회/감사 로그/백업 상태를 확인한다.
새 메뉴나 계약 요일별 UI는 이번 PART 1에서 제공하지 않는다.

## 6. Commit

```powershell
git commit -m "feat(schedule): add v9 schedule schema, transactional migration and repositories"
```
