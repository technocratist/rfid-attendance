# STEP 22-B PART 1 — 근무 달력 조회·상태 판정 로직

## 적용 전제
STEP 22-A PART 1~3이 적용된 v9 프로젝트에 폴더 구조대로 소스를 덮어씁니다.
기존 운영/개발 DB, 설정 파일, 직원용 EXE, 스키마 및 마이그레이션은 변경하지 않습니다.
추가 Python 패키지 설치도 필요하지 않습니다. 적용 전 커밋 및 DB 백업 권장.

이번 단계는 읽기 전용 데이터 계층 및 집계 엔진입니다.
근무 일정 메뉴의 GUI는 그대로이며, 전체 통합 달력과 직원 상세 달력은 각각 PART 2-A/B에서 연결합니다.

## STEP 22.B0 점검 결과 및 적용 범위
- v9 work_schedule_templates, work_schedules, work_schedule_substitutions 및 기존 work_day_status 활용.
- 기존 WorkScheduleRepository/EmploymentTermRepository에 범위 일괄 조회 기능 추가.
- 기존 생성 정책(schedule_on/expand)을 재사용하여 고정근무의 선택되지 않은 요일과 계약 기간 밖 날짜를 예상 근무에서 제외.
- 변동근무는 명시적으로 지정된 날짜만 예상 근무로 판단.
- 기존 work_day_status의 OFF/WEEKLY_REST/HOLIDAY는 조회 단계에서 명시적 휴무로 식별.
- STEP 22-A는 개별 지정 휴무의 편집·재생성 보존까지 구현하지 않았음. 기존에 휴무가 지정된 날짜의 정상 일정 생성 충돌을 읽기에서 REVIEW로 표시. 수동 일정·휴무 보존 및 생성 차단은 STEP 22-B PART 3의 쓰기 정책에서 구현할 예정. 조회로 DB를 변경하거나 일정을 자동 생성하지 않음.
- 소속 지점은 employee.workplace_code(현재 HR 정보) 필터임. 인증 세션 branch_id 범위를 넘지 않음. 과거 인사 이동 이력을 추정하지 않음.
- 직원 논리 삭제는 기존 직원 관리 정책과 동일하게 목록에서 제외. 개인 달력은 조회 가능한 무계약 직원도 열 수 있음.

## STEP별 구현
| STEP | 내용 |
|---|---|
| 22.9-A/B | 월과 겹치는 모든 근로계약 일괄 조회, 정상/추가/대타 일정, 휴무 유형, 직원 및 소속 지점 조회 |
| 22.10-A | month_cells(year, month, firstweekday=6), 기존 계약 달력 일요일 시작 유지, 42칸 |
| 22.11-A | 계약 외, 재직 기간 외, 지정 휴무, 근무, 취소, 미생성, 정기 휴무, 미지정, 대타로 대체, 검토 필요 |
| 22.12-A | 근무 시작일 기준, 실제 존재하는 유효 예정 일정으로만 시간·일수 집계 |
| 22.12-B | 날짜별 직원 및 복수 일정, 취소·예상 일정·미생성 상태 표시 데이터 |
| 22.12-C | KST 달력 날짜 기준 타임라인, 전날 익일 근무 유입, 휴게시간 구간별 근무 인원 |
| 22.T-F | 실제 임시 v9 DB 기반 테스트 및 관련 회귀 테스트 |

## 판정/집계 규칙
- OUTSIDE_EMPLOYMENT: 입사 이전/퇴직일 이후. 모순되는 일정이 존재하면 REVIEW.
- OUTSIDE_CONTRACT: 유효 계약 없음. 실제 등록된 추가근무는 보존하여 WORK 표시.
- DESIGNATED_OFF: work_day_status에 OFF/WEEKLY_REST/HOLIDAY 지정, 유효 일정이 없는 경우.
- WORK: 실제 유효 예정 일정 있음. 보조 missing_normal 플래그로 추가근무만 있고 정상 예정 일정이 누락된 경우도 구분.
- CANCELLED: 취소 이력 존재, 유효 일정 없음. 이전 계약의 취소 이력이 현재 계약의 미생성을 가리지 않음.
- MISSING: 정상 근무가 예상되지만 정상 일정이 없음(명시적 휴무/해당 정상 일정 취소/완전 대체 제외).
- REGULAR_OFF: 구체적 고정근무 패턴에서 선택되지 않은 요일.
- UNSPECIFIED: 근무조건 미확정/구체적 시간표 없음, 변동근무 미지정 날짜. 휴무나 결근으로 단정하지 않음.
- SUBSTITUTED: 활성 대타 연결로 원래 정상 일정 전 구간이 대체된 상태.
- REVIEW: 중복/잘못된 계약, 재직 및 일정 모순, OFF에 정상 일정 존재 등.
- 업무상 일별 근태 확정/급여 산정 상태와 완전히 분리. RFID 미태그를 결근으로 처리하지 않음.
- 월별 통계의 employee_count는 실제 유효 예정 근무 직원 수, work_day_count는 직원-날짜 쌍, calendar_work_day_count는 서로 다른 날짜 수. 하루 여러 근무는 근무일수/인원에 1회, 일정 건수·시간에는 각각 반영.
- 정상/추가/대타를 구분. 대타는 활성 substitution 연결을 근거로 판단하며 EXTRA 자체를 대타로 간주하지 않음.
- 활성 대타가 원래 일정의 일부/전체를 대체하면 중복 인력 집계를 방지하기 위해 원래 일정 유효 시간에서 대체 구간을 제외하여 표시. 원본은 변경하지 않음. 기존 취소 일정은 집계에서 제외.
- 근무 시작일 기준으로 월간/일간 예정 시간을 귀속. 1월 31일 22시~2월 1일 02시의 총 시간은 1월분; 2월 1일의 타임라인에는 00~02시 인원도 표시.
- 휴게 구간이 저장된 경우 정확한 근무 인원 집계. 레거시 휴게시간 길이만 있는 경우 휴게 시점을 추측하지 않고 시간대별 on_duty_min_count/max_count를 반환. 부분 대체 후 휴게시간 배분 불명확 시 net_seconds=None으로 검토 필요 표시. 일반 duration-only 근무의 총 순근무시간 자체는 계산 가능.
- 비정상적인 유효 일정 시간 중복은 임의로 합산하지 않고 조회 오류로 처리.
- 개인정보 보호: 조회 DTO에는 직원 이름/사번/직책/소속/재직 정보만, 전화번호·시급·비밀번호·카드 UID·메모·감사 로그 상세 미포함.

## API 예시
```python
from app.models.calendar_query import CalendarQueryCriteria
from app.services.calendar_query_service import CalendarQueryService

service = CalendarQueryService(access) # existing authenticated AdminSessionAccess
month = service.month(CalendarQueryCriteria(2027, 1, workplace_code="SS_GN1"))
print(month.statistics)
day = service.daily("2027-01-04", workplace_code="SS_GN1")
print(day.planned_employees, day.timeline)
employee = service.employee_month(employee_id, 2027, 1)
print(employee.days, employee.statistics)
```
month()는 직원 개인 일정과 전체 일자 집계/상세/타임라인을 하나의 인증된 읽기 스냅샷으로 반환. GUI는 month.days[n-1]로 바로 날짜 상세를 표시 가능. 필요 시 daily() 재호출.
workplace_code=None은 현재 인증 branch 내 전체, ""는 소속 미지정.
firstweekday는 Python Calendar 기준 월=0, 일=6.

## 테스트 / 사용 절차 (Windows PowerShell)
```powershell
python -c "from app.database.connection import get_connection; c=get_connection('data/attendance_dev_test.db',read_only=True); print('Schema:',c.execute('PRAGMA user_version').fetchone()[0]); c.close()"
python -m unittest discover -s tests -p "test_admin_calendar_query.py" -v
python -m unittest discover -s tests -p "test_admin_schedule_sync.py" -v
python -m unittest discover -s tests -p "test_admin_schedule_gui_integration.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```
개발 테스트에서는 임시 DB만 사용하므로 실제 attendance_dev_test.db에 테스트 데이터를 삽입하지 않습니다.
실제 GUI 실행 시 화면은 변경되지 않습니다.
```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

## Commit
```powershell
git commit -m "feat(calendar): add authenticated schedule calendar queries and staffing statistics" -m "Distinguish missing schedules, rest days and cancelled shifts; support overnight timeline and shared calendar models"
```
