# STEP 19.1~19.3 — 직원 DB v3 마이그레이션, Repository, Service

## 적용 기준 및 범위

STEP 18.11과 그 이전 STEP 18.8.1, 18.10.1 달력 업데이트까지 적용된 프로젝트를 기준으로 하는 증분 패치입니다. ZIP은 변경 파일만 포함하며 운영용 SQLite 데이터 파일, 계정, 비밀번호, EXE를 포함하지 않습니다.

- 19.1: 기존 employees 테이블 검토 및 SQLite 스키마 v2 -> v3, 명시적 오프라인 마이그레이션
- 19.2: 기존 RFID 전용 조회 메서드를 보존하고 직원 등록/조회/수정/검색/Paging 추가
- 19.3: 로그인 세션에 결합된 EmployeeService와 입력 검증, 동시성 및 근태 보존 안전장치
- 직원 신규 등록·수정 GUI는 STEP 19.4~19.5, 근태/퇴직 업무 화면은 19.6, 직원 감사 로그 전용 조회 및 변경 사유 UI 확장은 19.7, 근로계약/명부는 이후 단계입니다. 이번 단계는 기존 감사 로그 기반의 원자적 CREATE/UPDATE 기록만 선행 연동합니다.

## 1. 직원 DB 설계 (v3)

| 컬럼 | 타입 | 비고 |
| --- | --- | --- |
| employee_id | TEXT | 기존 PK, 신규 등록 시 UUID 자동 생성, 불변 |
| branch_id | TEXT | 기존 branches FK, 로그인한 작업 지점, 불변 |
| employee_code | TEXT | 기존 사번, 동일 지점 안에서 ASCII 대소문자를 무시하는 고유 인덱스 추가 |
| name | TEXT | 기존 이름, 신규/수정 시 필수 1~100자 |
| phone | TEXT NULL | 기존 전화번호, 선택 입력, 신규/수정 시 기본 형식 검사 및 문자열 정규화 |
| position | TEXT NULL | **신규**, 직책, 선택 입력 1~80자, 기존 직원 NULL |
| hired_on | TEXT | 기존 입사일, 실제 ISO YYYY-MM-DD |
| resigned_on | TEXT NULL | 기존 퇴직일, 입사일 이전 불가, RESIGNED일 때 필수 |
| status | TEXT | 기존 ACTIVE / INACTIVE / RESIGNED |
| created_at | INTEGER | 기존 Unix epoch, 최초 등록 시각, 불변 |
| updated_at | INTEGER | 기존 마지막 수정 시각 |
| revision | INTEGER | **신규**, 초기 1, 업데이트마다 +1, 낙관적 동시성 |

- 이름/사번/전화번호 등의 신규 입력은 Service에서 검사합니다. 전화번호는 선택이며 국내외 번호의 기본 형식(숫자 7~15개, 선행 + 및 통상적인 공백/하이픈/괄호)을 확인합니다. 번호의 실재 여부나 국가별 유효성은 검증하지 않습니다. 정상 입력은 선행 0을 보존하는 문자열로 저장(010-1234-5678 -> 01012345678). 기존 DB 전화번호는 마이그레이션에서 변경하지 않습니다.
- 기존 ACTIVE 직원의 예정 퇴직일을 지원하는 출퇴근 로직을 보존합니다. RESIGNED에는 퇴직일 필수. 미래 입사일·예정 퇴직일 입력은 가능하되 RFID는 기존 근무일 검증을 적용합니다.
- INACTIVE는 기존 휴직·비활성 상태를 의미합니다. 구체적인 휴직 구분이나 인사 발령/재입사 이력은 이후 확장 대상입니다.
- 사번은 신규/수정 시 앞뒤 공백 제거, 비어 있지 않은 1~64자. 기존 사번은 재부여하지 않습니다. 다른 지점끼리는 같은 사번 사용 가능. SQLite NOCASE는 ASCII 영문 대소문자 기준이며 모든 유니코드 casefold를 구현하지 않습니다.
- 추가 가드: 실제 ISO 날짜, 입사/퇴직일 순서, employee_id/branch_id/created_at 불변, 신규 revision=1, 수정 revision=이전+1. INSERT OR REPLACE로 기존 사번/ID를 교체하는 방법을 차단합니다. 인덱스는 지점+사번, 지점+재직상태+이름으로 구성.
- 기존 직원의 이름·전화번호·사번·일자·상태와 모든 FK 데이터는 그대로 보존. 과거 v2 데이터가 신규 Service 검증 기준을 만족하지 않더라도 자동 수정하지 않으며 관리자가 이후 검토·정정할 수 있습니다. 대소문자만 다른 동일 지점 사번이 있으면 유일 인덱스가 생성될 수 없으므로 사전 검사에서 중단하고 자동 병합하지 않습니다.
- 소속 변경(다른 지점 이동)은 기존 card_assignments, attendance_records, payroll 등의 복합 FK 및 이력을 건드리므로 이 단계에서 제공하지 않습니다. 새로운 관리 지점에서 로그인하면 해당 지점 직원만 읽고 수정합니다. 이동 정책/이력은 별도로 설계합니다.

## 2. 마이그레이션 실행 순서

Windows PowerShell, 프로젝트의 기존 .venv 및 프로젝트 루트 기준.

1. ZIP을 기존 프로젝트에 폴더 구조대로 덮어씁니다. 직접 수정한 파일이 있다면 patch로 차이를 먼저 확인하세요. 운영 DB는 ZIP에 없으며 이번 작업에서 직접 변경하지 않습니다.
2. 먼저 이전에 사용한 관리자 테스트용 v2 DB에서만 테스트합니다. 직원용 RFID CLI/GUI, 관리자 GUI, 관련 자동 실행/감독 및 백업 작업을 모두 정상 종료한 상태에서 진행합니다. 잠금은 기존 출퇴근 launcher lock과 SQLite BEGIN IMMEDIATE를 재사용하지만 수동으로 실행된 프로그램/유휴 관리자 GUI를 전부 감지한다는 보장은 없으므로 직접 종료 확인이 필요합니다.

```powershell
$testDb
if ([string]::IsNullOrWhiteSpace($testDb) -or -not (Test-Path -LiteralPath $testDb -PathType Leaf)) { throw "관리자 테스트 DB 경로를 지정하세요." }
python -m scripts.migrate_employees --db "$testDb" --check
```

`MIGRATION_CHECK_OK schema=2 employees=N (no migration)` 확인. 이 명령은 읽기 전용 점검이며 파일을 업데이트하지 않습니다. v1이면 기존 STEP 18.8.1 마이그레이션으로 먼저 v2를 적용해야 합니다. 기존 관리자가 있다면 활성 최고 관리자 지정이 필요하며, 계정이 없는 경우에만 생략 가능합니다. 현재 v3이면 적용할 필요가 없습니다.

```powershell
python -m scripts.migrate_employees --db "$testDb" --apply
```

실행 후 `MIGRATION_OK schema=3 employees=N` 및 `PRE_MIGRATION_BACKUP=...` 출력 확인. 백업 경로는 기본적으로 DB 파일 옆에 `<원본명>.pre_v3_<시각>_<고유값>.db` 파일입니다. `--backup`으로 새 백업 파일 경로를 지정할 수 있습니다(기존 파일에는 덮어쓰지 않음). 백업 파일은 민감한 개인정보/급여/인증 정보를 포함할 수 있으므로 적절한 접근 권한으로 보관하세요.

- 백업은 SQLite backup API로 WAL의 커밋된 데이터까지 포함하는 독립 DELETE-mode DB를 생성하고, 무결성 및 외래키 검사 후 no-clobber 방식으로 게시합니다.
- 마이그레이션은 한 트랜잭션에서 ADD COLUMN, INDEX/TRIGGER 생성, user_version 변경을 수행합니다. 실패 시 롤백하고 생성된 백업은 보존합니다. 성공한 DB에서 반복 실행하면 ALREADY_MIGRATED로 종료합니다.
- 운영 DB의 자동 백업/복구는 기존 기능을 유지합니다. 마이그레이션 백업은 별도 보관본이며 자동 백업의 manifest 묶음과 다릅니다. 운영 v3 데이터가 쓰인 뒤 옛 v2 백업으로 덮어쓰면 그 후 기록이 손실될 수 있으므로 자동 롤백/덮어쓰기를 하지 마세요.
- `schema_v3.sql`은 신규 **빈 DB** 초기 생성 전용입니다. 기존 파일에 직접 실행하지 마세요.

3. v3 확인:

```powershell
python -c "import sys; from app.database.connection import get_connection; c=get_connection(sys.argv[1],read_only=True); print('schema:',c.execute('PRAGMA user_version').fetchone()[0]); print('employees:',[tuple(r) for r in c.execute('PRAGMA table_info(employees)')]); print('integrity:',c.execute('PRAGMA integrity_check').fetchone()[0]); print('fk:',c.execute('PRAGMA foreign_key_check').fetchall()); c.close()" "$testDb"
```

`schema: 3`, `position`, `revision`, `integrity: ok`, `fk: []` 확인.

### 운영 DB 및 기존 EXE 주의

이번 패치는 새 Python 소스에서 v1/v2/v3을 모두 지원하도록 공통 버전 검사, 관리자 역할·로그·백업 검사 및 시스템 상태 표시까지 연동합니다. 직원 관리 Service는 v3만 사용합니다. 관리자 GUI는 기존처럼 v2 이상을 요구합니다.

기존에 이미 빌드하여 배포한 STEP 16.2/16.3.8 EXE는 내부에 이전 버전 확인 코드가 들어 있으므로 v3 DB를 지원하지 않습니다. **운영용 attendance.db 및 attendance_hardware_test.db는 당장 변경할 필요가 없습니다.** 운영 마이그레이션 전, 기존 EXE/자동 실행을 중단하고 새 소스로 Windows에서 EXE를 재빌드하여 v3 테스트 DB로 정상 태깅, 자동 백업 및 재실행을 확인하세요. 기존 build_gui.ps1/build_cli.ps1은 dist가 이미 존재하면 덮어쓰지 않으므로 기존 산출물과 설정을 별도 보관 후 빌드 절차를 진행합니다. 관리 GUI EXE는 STEP 26에서 개발 예정입니다. DB/로그/백업 경로 및 WAL 정책은 변경하지 않습니다.

## 3. EmployeeRepository 및 EmployeeService 사용 방식

기존 get_employee(), get_employee_by_code()는 RFID의 v1/v2/v3 조회용으로 보존합니다. 신규 관리용 메서드는 v3 전용입니다.

| Repository | Service | 역할 |
| --- | --- | --- |
| insert | register(EmployeeInput) | 신규 직원 생성(UUID 및 세션 지점 자동 지정) |
| get | get(employee_id) | UUID 조회 |
| get_by_code | get_by_code(employee_code) | 동일 지점 사번 조회 |
| search | search(keyword="",status=None,limit=100,offset=0) | 이름, 사번, 전화번호, 직책 부분 검색 및 상태 필터, 결과/건수 |
| update | update(employee_id,EmployeeInput,expected_revision=N) | 정보 수정 및 충돌 검사 |

EmployeeService는 AdminSessionAccess를 생성자에 전달받습니다. 실제 로그인으로 발급된 세션만 사용하며, DB 주소·작업 지점·관리자 ID를 임의 변경하거나 요청에 주입할 수 없습니다. 최고 관리자와 일반 관리자 모두 해당 작업 지점의 직원 관리가 가능합니다. 직원 관리 Service의 새 접근은 로그인되지 않았거나 만료/변경된 세션에서 제한됩니다. 조회는 일관된 읽기 트랜잭션을 사용하고 마지막에 세션을 다시 확인합니다. 쓰기는 같은 DB 연결의 BEGIN IMMEDIATE 안에서 인증·중복 사번·현재 버전·안전 상태를 검증하고, 수정 및 감사 기록 후 마지막에 세션을 재검증합니다. 기존 관리자 인증의 세션 종료 감사 로그 지연 정책을 유지하여 중첩 쓰기 잠금을 방지합니다.

revision이 맞지 않으면 EmployeeConflict로 처리하여 관리자가 새 데이터를 조회하도록 합니다. 같은 값으로 수정 요청한 경우 중복 감사 로그 또는 revision 증가가 발생하지 않도록 합니다. 미종료 근무(OPEN 또는 종료 시각이 없는 비무효 기록)가 존재하면 기존 근무가 영구 미종료 상태가 될 수 있으므로 비활성/퇴직 상태 변경과 입·퇴사일 변경을 차단합니다. 카드가 아직 유효하게 할당되어 있으면 RESIGNED 변경을 차단합니다. 실제 카드 회수 UI는 STEP 20, 근태 누락 보완은 STEP 23에서 개발합니다. 기존 근무일 범위와 충돌하는 입·퇴사일 변경도 차단합니다.

예시(파이썬 Service 사용 구조, 이번 단계에서는 별도 직원 GUI 없음):

```python
from app.services.admin_session_access import AdminSessionAccess
from app.services.employee_service import EmployeeService
from app.models.employee import EmployeeInput
from dataclasses import replace

# auth: 동일 DB와 지점에 연결된 AuthService
# session: auth.login(...)으로 실제 발급된 현재 세션
service = EmployeeService(AdminSessionAccess(auth, session))
employee = service.register(EmployeeInput(
    employee_code="E001",
    name="테스트 직원",
    phone="010-0000-1234",
    position="직원",
    hired_on="2026-12-29",
))
employee = service.update(
    employee.employee_id,
    replace(employee.as_input(), position="팀장"),
    expected_revision=employee.revision,
)
page = service.search(keyword="직원", status="ACTIVE", limit=100)
```

실제 사용 시 입력은 GUI에서 수집할 예정입니다. 예제 코드를 운영 DB에 직접 실행하지 마세요. 테스트는 전부 별도 임시 DB를 생성해 자동으로 정리합니다.

## 4. 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_employee_management.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

신규 단일 테스트 21개. 실제 Windows 환경에서 기존 관리자 GUI 엄격 검증 및 전체 테스트를 수행합니다. 테스트 검증 범위:
- 8개 마이그레이션 시나리오: 모든 기존 테이블 값 보존, v2 백업, FK/무결성, 새 v3/기존 v2 마이그레이션 동등성, v1/누락/잠금/중복 사번/부분 DDL 차단, 실패 롤백, 반복 안전, v3 백업/복구, 기존 대시보드 및 인증, CLI preflight.
- 2개 Repository 시나리오: 트랜잭션, 지점, revision, 중복 및 날짜/ID 가드.
- 2개 입력 검증 시나리오.
- 8개 Service 시나리오: 등록·조회·수정·검색·페이지·권한·충돌·세션·감사 로그 및 오류·동시 등록·RFID 업무 제약.
- 1개 기존 v2 호환 시나리오: 로그인 가능, 직원 Service만 마이그레이션 요구.

테스트 실행기에 새 파일이 자동 포함됩니다. Windows 하드웨어 및 화면 검증 결과는 사용자가 확인해야 합니다. 실측 결과는 STEP19_1_3_TEST_RESULTS.txt를 참조하세요.

## 5. 수동 검증

- 테스트 DB v3 마이그레이션 전후 관리자 계정 로그인, 기존 대시보드/감사 로그/시스템 상태(v3)를 확인.
- 기존 직원 및 출퇴근 기록 수, DB 무결성 표시 확인.
- 이미 RFID 등록된 임시 DB라면 새 소스 기반 직원용 GUI/CLI로 테스트 태그 수행. 운영 DB의 실제 기록에 영향을 주지 않을 것.
- 신규 직원 입력 폼은 STEP 19.4부터 사용 가능. 현재 단계의 직원 CRUD는 전용 자동 테스트에서 확인.

## 6. Git commit

```powershell
git commit -m "feat(employees): migrate schema v3 and add authenticated employee repository and service"
```

STEP 19.1~19.3 검증 이후 STEP 19.4 직원 신규 등록 GUI로 진행합니다.
