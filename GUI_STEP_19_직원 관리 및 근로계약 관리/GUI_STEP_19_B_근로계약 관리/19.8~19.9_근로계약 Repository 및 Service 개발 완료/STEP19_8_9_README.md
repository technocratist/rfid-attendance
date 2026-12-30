# STEP 19.8~19.9 — 근로계약 Repository 및 Service

## 적용 및 범위

STEP 19.7.1(직원 정보 관리 개선, SQLite v4) 기준 증분 패치. ZIP의 폴더 구조대로 프로젝트 루트에 복사합니다. 기존 파일이나 운영 DB를 덮어쓰지 않습니다. 마이그레이션 및 추가 패키지 설치는 필요 없습니다. DB 스키마 v4와 기존 employment_terms 테이블/기간 중복 트리거를 이용합니다.

이번 단계는 Tkinter 화면이 아닌 데이터 계층과 업무 로직 개발입니다. 기존 관리자 GUI, RFID CLI/GUI, 인증 및 자동 백업에는 변경이 없습니다. 19.10~19.14에서 시급·계약 기간·근무 조건 입력 화면과 이력 화면을 연결할 수 있습니다. 기존 AuditService를 통해 등록/정정/변경/갱신 감사 로그는 DB에 저장되지만 관리자 감사 로그 GUI의 근로계약 유형 표시는 STEP 19.14에서 연결할 예정입니다.

## 1. 데이터 구조

| 필드 | 의미 |
| --- | --- |
| term_id | 근로계약 UUID |
| employee_id | 직원 UUID (인사정보/출퇴근 구조와 연결) |
| effective_from | 적용 시작일 포함, YYYY-MM-DD |
| effective_to | 적용 종료일 미포함, NULL = 무기한 |
| hourly_wage_krw | 계약 시급(원, 양의 정수) |
| schedule_type | FIXED(고정) / VARIABLE(변동) |
| weekly_contract_seconds | 주 소정근로시간(초), 0~144000(기존 스키마 범위) |
| weekly_contract_days | 주 소정근로일수, 1~7 |
| normal_worker_days_per_week | 통상근로자 주 소정근로일수(선택, 1~7) |
| week_start_weekday | 0=월요일 ~ 6=일요일(기본 0) |
| weekly_rest_weekday | 주휴일 요일(선택, 0~6) |
| note | 관리 메모(선택, 500자 이내 일반 텍스트) |
| created_at | DB 등록 시각(Unix seconds) |

고정근무는 주 소정근로시간·일수가 필수입니다. 변동근무는 해당 값 미정(NULL)을 허용합니다. 날짜는 1970~9998년 실제 ISO 날짜를 검증합니다. 빈 종료일은 NULL로 저장합니다. 시급의 최저임금 충족 여부, 주휴수당, 인센티브, 실제 급여 계산은 STEP 24~25에서 구현합니다. 기존 DB의 KRW 시급 필드와 KST 업무 날짜를 그대로 사용하며, JPY 통화 및 다국가 급여 정책은 이번 단계에 포함하지 않습니다.

### 종료일 미포함 원칙

기존 v1 DB 명세와 트리거가 [시작일, 종료일) 방식입니다. 예를 들어 2027년 1~3월 근로계약은 아래처럼 표현합니다.

```text
effective_from = 2027-01-01
effective_to   = 2027-04-01
```

3월 31일까지 유효하며 4월 1일부터는 종료된 계약입니다. 하루 계약의 종료일도 시작일 + 1일이 되어야 합니다. 향후 GUI에서 사용자에게 계약 마지막 근무일(포함)을 입력받을 경우 DB 저장 시 다음 날(미포함)로 변환하도록 구현해야 합니다. 연속된 두 계약의 종료일과 시작일이 같을 수 있고, 계약 공백은 허용합니다. 빈 기간에 직전 계약으로 추정하거나 기본 시급을 자동 적용하지 않습니다.

## 2. Repository

`EmploymentTermRepository(conn)`

| 메서드 | 역할 |
| --- | --- |
| get(branch_id, term_id) | 지점 내 단일 계약 조회 |
| history(branch_id, employee_id, limit, offset) | 직원 계약 이력(최신 시작일 우선, 페이지 조회) |
| applicable(branch_id, employee_id, on_date) | 지정 날짜의 원본 계약 범위 조회, 없는 경우 None |
| overlaps(branch_id, employee_id, start, end, exclude_term_id) | 기간 중복 검사 |
| latest(branch_id, employee_id) | 최신 시작일 계약 조회 |
| has_final_payroll(branch_id, employee_id, start, end) | 해당 기간 확정 급여 존재 여부 |
| insert(branch_id, employee_id, term_id, data) | 계약 저장 |
| update(branch_id, term_id, data, expected) | 계약 정정 또는 기존 계약 종료 |

모든 SQL 값은 바인딩하고, 계약 테이블을 employees와 JOIN하여 기존 RFID DB 지점(branch_id)으로 범위를 제한합니다. Repository는 신뢰된 내부 호출용이며 인증·트랜잭션은 Service에서 관리합니다. Repository의 과거 계약 조회는 논리 삭제 직원의 데이터도 보존·조회할 수 있게 하되, 삭제 직원의 쓰기는 금지합니다. 직원 관리 Service의 일반 계약 조회 및 수정에서는 논리 삭제 직원을 제외합니다. 향후 급여 계산 계층은 인증 스코프 안에서 과거 기록을 별도로 조회하는 구조로 확장할 수 있습니다.

## 3. Service

`EmploymentTermService(access: AdminSessionAccess)`

| 메서드 | 역할 |
| --- | --- |
| register(employee_id, data) | 신규 계약 등록 |
| get(term_id) | 특정 계약 조회 |
| history(employee_id, limit=100, offset=0) | 직원별 전체 계약 이력 |
| current(employee_id) | KST 오늘 기준 적용 계약 |
| applicable(employee_id, on_date) | 특정 업무 날짜의 유효 계약 판정 |
| update(term_id, data, expected=before) | 기존 계약의 명시적 정보 정정 |
| change(term_id, data, expected=before) | 계약 조건 변경(기존 기간을 분리하여 새 계약 생성) |
| renew(term_id, data, expected=before) | 최신 근로계약 갱신(이전 계약 정리 + 새로운 계약 등록) |

연결된 `AdminSessionAccess`에서 관리자 및 branch_id를 확인하며 API에서 임의의 지점, 관리자 ID, DB 경로를 전달받지 않습니다. 최고 관리자와 일반 관리자가 로그인한 작업 지점 내의 계약 관리에 접근할 수 있습니다. 기존 인사정보 workplace_code는 변경하지 않습니다.

근로계약 시작일은 입사일 이후(포함), 퇴직일이 있는 직원의 신규/정정/변경/갱신 계약은 퇴직일(포함)을 넘길 수 없습니다. 퇴직일 변경은 기존 EmployeeService를 그대로 유지하므로 기존 무기한 계약에 퇴직일이 나중에 등록되면 계약 원본은 그대로 남고 적용일 조회는 퇴직일 이후 None입니다. 계약 적용 범위는 실제 출퇴근 여부와 분리합니다. 휴직 상태 자체는 계약 존재를 의미하지 않거나 계약을 자동 종료시키지 않으며, 향후 급여·근태 정책에서 별도 판정합니다.

### 코드 예제 (향후 GUI Controller에서 사용)

```python
from dataclasses import replace
from app.models.employment_term import EmploymentTermInput
from app.services.employment_term_service import EmploymentTermService

# access: 기존 AuthService 성공 로그인에서 발급된 AdminSessionAccess
# employee_id: EmployeeService로 조회한 직원 UUID
service = EmploymentTermService(access)
data = EmploymentTermInput(
    effective_from="2027-01-01",
    effective_to="2027-04-01",
    hourly_wage_krw=12000,  # 테스트 예시
    schedule_type="FIXED",
    weekly_contract_seconds=15 * 3600,
    weekly_contract_days=3,
)
contract = service.register(employee_id, data)
# 2027-02-01부터 조건 변경; 원래 4월 1일 종료일은 유지
changed = service.change(contract.term_id,
    replace(data, effective_from="2027-02-01", hourly_wage_krw=13000),
    expected=contract)
# 이전 조건과 새 조건은 서로 다른 UUID로 남음
assert service.applicable(employee_id, "2027-01-31").hourly_wage_krw == 12000
assert service.applicable(employee_id, "2027-02-01").hourly_wage_krw == 13000
# 4월 1일부터 최신 계약 갱신 (무기한 계약)
renewed = service.renew(changed.term_id,
    replace(data, effective_from="2027-04-01", effective_to=None),
    expected=changed)
history = service.history(employee_id).items
```

위 코드는 별도 실행 스크립트가 아니라 API 사용 예시입니다. 운영 DB에서 입력 예시를 실행하지 말고 포함된 자동 테스트를 사용하세요.

### 정정, 변경 및 갱신 사용 기준

- update: 오입력 정정 등 명시적으로 기존 row 수정. 수정 전후 감사 로그 보존. 확정 급여 기간에 영향을 주는 변경 차단. 값이 동일하면 DB/감사 로그 변경 없음. 정상적인 계약 조건 변경은 change/renew 사용.
- change: 선택한 계약 기간 내부의 적용 시작일로만 변경 가능. 기존 종료일 유지, 이전 row 종료일을 새 시작일로 설정, 신규 row 생성.
- renew: 최신 시작일 계약을 선택해 더 늦은 시작일로 갱신. 이전 계약과 새 시작일이 겹치면 이전 기간 종료, 이미 종료됐다면 그대로 보존. 미래 계약이 선등록되어 있으면 가장 최근 계약 기준으로 갱신해야 함. 기간 중복은 차단.
- 동시 수정: v4 employment_terms에는 revision 컬럼이 없어 expected에 반환된 불변 계약 스냅샷 전체를 전달합니다. BEGIN IMMEDIATE 안에서 현재 DB 스냅샷과 비교하고 다르면 수정 차단합니다. 값이 변경되었다가 원래대로 복구된 ABA 이력까지 탐지하는 버전 번호는 STEP 19.14에서 필요 시 확장할 수 있습니다.
- 확정 급여가 있는 기간의 계산 조건/계약 범위 변경 차단. 경계만 변경하는 경우 실제로 추가/제외되는 범위만 확인하고, 메모만 정정하면 계산 결과에 영향을 주지 않으므로 허용. 기존 종료일 이후 새 계약·미래 변경 가능. 확정 기간을 정정하는 공식 절차 및 재정산 버전은 후속 STEP 25에서 관리.
- AuditService.track을 이용해 각 변경 row의 변경 전후 값, 처리 관리자, 고정 업무 사유, 시각 저장. note는 비공개 값으로 비교하여 변경 여부만 저장. 신규 계약/이전 종료를 각각 기록하며 둘 중 하나라도 실패 시 전체 롤백. 삭제 API 미제공, 기존 출퇴근·급여 기록 보존. 기존 중복 트리거와 서비스 검증 이중 적용. 레거시 데이터가 실제 날짜에 둘 이상 적용되면 임의 선택하지 않고 오류를 반환.

## 4. 테스트

테스트마다 자체 임시 SQLite DB를 생성하고 정리합니다. 실제 attendance.db, attendance_hardware_test.db, 관리자 테스트 DB를 수정하지 않습니다.

```powershell
python -m unittest discover -s tests -p "test_admin_employment_terms.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

검증 대상: 정상 등록/조회, 종료일 미포함, 무기한, 계약 공백, 중복/동시 등록, 고정/변동 입력 검증, 기존 v4 DB/마이그레이션 데이터 보존, 기존 트리거 검증, 다른 지점 접근 차단, 삭제 직원 제한, 만료 세션 롤백, 스냅샷 충돌, 갱신 중 감사 로그 실패 롤백, 확정 급여 보호. 실행 결과는 동봉 TEST_RESULTS 참고. 이번 단계에 근로계약 GUI가 없으므로 GUI 수동 입력 테스트는 후속 개발에서 수행합니다.

## 5. Git commit

```powershell
git commit -m "feat(employment): add contract repository and transactional term management service"
```
