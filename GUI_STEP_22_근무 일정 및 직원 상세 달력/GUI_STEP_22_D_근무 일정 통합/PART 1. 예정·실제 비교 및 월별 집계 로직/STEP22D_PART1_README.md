# STEP 22-D PART 1 · 예정·실제 근무 비교와 월별 대타 집계

STEP 22-C PART 3과 v10이 적용된 프로젝트 루트에서 app, tests 폴더를 병합합니다. 신규 Python 파일 6개만 추가합니다. GUI 메뉴 변경은 PART 2 예정입니다. DB 파일, 스키마 변경, 설치 의존성, 직원용 EXE 변경은 없습니다.

## 검증

프로젝트 루트에서 실행하세요. 테스트는 임시 SQLite DB와 가상 직원·태그를 사용합니다. 비정상 데이터 검증 1건은 해당 테스트의 임시 DB에서만 휴게시간 중복 차단을 확인한 뒤 트리거를 제거해 과거 오류 데이터를 재현합니다.

```powershell
python -m unittest discover -s tests -p "test_admin_schedule_comparison.py" -v
python -m scripts.migrate_substitutions --db data/attendance_dev_test.db --check
```

두 번째 명령은 기존 개발 DB의 v10 적용 여부만 확인합니다. 운영 DB의 마이그레이션은 필요하지 않습니다(이미 v10인 경우).

## 호출

기존 관리자 GUI의 로그인된 AdminSessionAccess 객체를 access로 전달합니다. 개인별 조회는 employee_id로만 지정하며 지점 권한은 로그인 세션에서 결정됩니다. 지점 필터는 직원의 인사정보 소속입니다.

```python
from app.models.schedule_comparison import ScheduleComparisonCriteria
from app.services.schedule_comparison_service import (
    ScheduleComparisonService, MonthlySubstitutionService,
)

query = ScheduleComparisonCriteria(2027, 1)
month = ScheduleComparisonService(access).month(query)
rows = month.rows
roster = month.statistics
# 명부만 별도로 읽을 경우
personal = MonthlySubstitutionService(access).month(
    ScheduleComparisonCriteria(2027, 1, employee_id=employee_id)
)
```

같은 화면에서 두 결과가 모두 필요하면 한 번 호출한 month를 재사용하세요. 월마다 별도 읽기 스냅샷을 사용합니다. 기존 달력의 직원 범위(재직 기간, 논리 삭제 제외)와 21단계의 시각·휴게 검증을 재사용합니다. GUI용 UID, 전화번호, 자유 입력 대타 사유는 반환하지 않습니다.

## 판정 기준

- KST, 초 단위, 차이는 실제에서 예정을 뺀 값입니다. 양수 출근 차이는 지각 의심, 음수 퇴근 차이는 조퇴 의심입니다. 늦은 퇴근 또는 순근무 초과는 초과 의심입니다. 허용 오차는 0초입니다. 태그 전 예정 시작 시각에 도달하면 누락 의심으로 표시합니다.
- 동일 직원의 유효 일정과 실제 기록을 시작 포함·종료 제외로 연결합니다. 겹치지 않으면 가장 가까운 일정으로 추측하지 않습니다. OPEN은 확인된 출근 시점만 연결합니다. 일정 종료 또는 장시간 미퇴근 기준을 넘으면 퇴근 누락 의심입니다.
- 예정일 기준 앞뒤 2일의 이웃 일정을 포함합니다. 야간 연결은 예정 시작일, 일정 없는 실제 기록은 저장된 work_date 기준입니다. 월 경계 복수 연결은 양월에 검토용으로 표시할 수 있습니다. 그 경우 실제 시간을 배분하지 않습니다. 원시 행을 월간 합계로 더하지 말고 statistics를 사용하세요.
- 전체 대체, 취소, 무효는 EXCLUDED입니다. 원래 근무자의 잔여 구간만 사용합니다. 중간 대체로 구간이 갈라지거나 1:N, N:1, N:M이면 ALLOCATION_REQUIRED입니다. 분할 세션을 임의 합산하지 않습니다.
- 실제 휴게 미등록은 예정 휴게 0분인 경우에도 BREAK_UNCONFIRMED와 순근무 None입니다. 기록된 휴게 분량이 유효하면 비교에 사용합니다. 시각 의심·무효·이상 기록과 미종료 세션은 실적에 합산하지 않습니다.
- count는 유효 대타 일정 수, days는 중복 제거한 대타 근무일수입니다. normal_days는 잔여 구간이 있는 정상 근무일수입니다. planned_seconds는 대타 예정 순근무 합계입니다. comparable_seconds는 비교 가능한 실제 순근무 소계입니다. pending_count 또는 upcoming_count가 있으면 actual_seconds는 None입니다. review_count는 비교 가능하더라도 차이가 있으면 포함합니다. 이 수치는 근태·급여 확정값이 아닙니다.
- 조회는 기존 관리자 세션을 검증하는 읽기 전용 트랜잭션으로 수행합니다. RFID, 일정, 일별 근태, 수당, 급여를 수정하지 않습니다. 세션 만료 등의 인증 감사 처리는 기존 인증 계층을 따릅니다.

## 22.26-A 감사 로그 점검

기존 AuditRepository에서 employment_terms의 weekday_templates, work_schedules의 term_id/source/휴게 구간/revision, work_day_status의 day_type, work_schedule_substitutions의 양쪽 일정·근무지·사유 코드·교체 전 ID를 확인했습니다. 상세 사유는 비공개로 유지합니다. 기존 저장 경로와 감사 실패 롤백 테스트를 재사용했으며 조회 과정에서 변경 감사 로그를 추가하지 않습니다.

## 성능과 범위

STEP22D_PART1_TEST_RESULTS.txt에 실행 환경, 전체 대상 모듈별 결과, EXPLAIN QUERY PLAN과 측정값을 기록했습니다. 가상 직원 60명 × 월 20건 × 12개월의 정상 일정, 실제 세션, 휴게 각 14,400건을 사용합니다. 테스트 데이터 생성과 GUI 렌더링은 측정에서 제외됩니다. 500건 페이지 제한 없이 1,200쌍을 조회합니다. 성능 수치는 환경에 따라 달라지며 Windows 운영 환경 및 대타 혼합 부하 검증은 PART 3 범위입니다.
