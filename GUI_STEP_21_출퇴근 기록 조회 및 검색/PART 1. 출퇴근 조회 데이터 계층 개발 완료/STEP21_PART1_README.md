# STEP 21 PART 1 — 출퇴근 조회 데이터 계층

기준: STEP 20.14까지 적용된 SQLite v8 프로젝트. STEP 20.11~13의
GUI 종료 hotfix를 적용한 프로젝트에도 덮어쓸 기존 파일이 없으므로 호환됩니다.

## 적용 방법

1. 기존 소스의 Git 상태 및 백업 확인.
2. ZIP을 프로젝트 루트에 압축 해제. 새 Python 파일 5개와 단위 테스트 1개가 추가됩니다.
3. 기존 DB는 그대로 사용합니다. attendance_dev_test.db, attendance.db,
   attendance_hardware_test.db, attendance_test_v4.db 등 어떤 DB 파일도 ZIP에 넣지 않았습니다.
4. 아래 검증 명령을 실행합니다.

```powershell
python -m unittest discover -s tests -p "test_admin_attendance_query.py" -v
python -m unittest discover -s tests -p "test_attendance*.py" -v
python -m unittest discover -s tests -p "test_admin_rfid_card_core.py" -v
python -m unittest discover -s tests -p "test_admin_card_state_integrity.py" -v
python -m unittest discover -s tests -p "test_admin_card_employee_integration.py" -v
python -m unittest discover -s tests -p "test_admin_employee_roster*.py" -v
python -m unittest discover -s tests -p "test_admin_session.py" -v
```

GUI 전체 테스트 및 전체 프로젝트 회귀 테스트는 필요 시 실행:
```powershell
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

기존 테스트 DB 스키마 확인만 하는 명령:
```powershell
python -c "from contextlib import closing; from app.database.connection import get_connection; c=get_connection('data/attendance_dev_test.db',read_only=True); print('schema:',c.execute('PRAGMA user_version').fetchone()[0]); c.close()"
```

v8이면 마이그레이션 또는 EXE 재빌드 불필요.
PART 1은 관리 화면에 연결하기 전이므로 기존 관리자 GUI에서 새 테이블은 보이지 않습니다.
GUI 수동 검증은 PART 2부터 `python admin_gui.py --db data/attendance_dev_test.db --branch-code BR`로 진행합니다.

## 신규 모듈

- `app/models/attendance_query.py`: immutable 조회 조건/DTO/상태 Enum/오류
- `app/repositories/attendance_query_repository.py`: 출퇴근 레코드, 조건별 페이징 및 전체 조건 집계
- `app/repositories/attendance_event_query_repository.py`: RFID 원본 이벤트 조회/상세와 명시적 연결 이력
- `app/services/attendance_query_policy.py`: 검색 검증, 표시 형식, 상태 분류 정책
- `app/services/attendance_query_service.py`: 기존 AdminSessionAccess를 통한 읽기 전용 트랜잭션, 권한, DTO 변환
- `tests/test_admin_attendance_query.py`: v8 실제 DB fixture 기반 테스트. 운영/개발 DB 수정 없음.

## 조회 API (PART 2/3/4에서 재사용)

기존 컨트롤러의 **현재 인증된 AdminSessionAccess** 객체를 전달합니다.
아래는 GUI 연결 코드 예시이며 독립 실행 명령이 아닙니다.

```python
from app.models.attendance_query import (
    AttendanceQueryCriteria, AttendanceEventCriteria, AttendanceStatus,
)
from app.services.attendance_query_service import AttendanceQueryService

# access: 기존 로그인 성공 후 생성된 AdminSessionAccess
service = AttendanceQueryService(access)
criteria = AttendanceQueryCriteria(
    start_date="2026-12-01",
    end_date="2026-12-31",
    keyword="김",
    workplace_code="SS_GN1",
    status=AttendanceStatus.COMPLETED,
    sort_by="worked_seconds",
    descending=True,
    limit=100,
)
page = service.search(criteria)
# page.items: AttendanceRecordView tuple (100건 이내)
# page.total: 동일 조건 전체 건수
# page.statistics: 동일 조건 전체 합계 (페이지와 무관)
# page.as_of: 이번 조회의 상태 판정 기준 시각 (epoch)
grouped = service.statistics_by_employee(criteria)

# 예외 RFID 이벤트만 조회함; 정상 출퇴근까지 보려면 include_success=True
events = service.events(AttendanceEventCriteria(
    start_date="2026-12-01", end_date="2026-12-31",
))
if events.items:
    detail = service.event_detail(events.items[0].event_id)
    # 기본 마스킹; SUPER_ADMIN이 명시적으로 요청해야만 UID 원문 반환.
    # privileged_detail = service.event_detail(events.items[0].event_id, reveal_uid=True)
```

### 조회 기준

- 인증 세션과 같은 DB 및 branch_id만 대상으로 합니다. 직원 소속 지점은
  [STEP 19의 인사정보 workplace_code]이며 RFID 단말기 branch_id와 독립적입니다.
- 검색 조건은 AND 조합, keyword는 이름 또는 사번의 부분 일치입니다.
  %, _ 등은 와일드카드가 아니라 리터럴 문자로 처리합니다.
- 날짜 생략 시 처음부터 전체 조회 가능. 시작일/종료일 각각 생략 가능.
  출퇴근 기록은 저장된 work_date를 사용하며 기간 양쪽 모두 포함합니다.
  RFID 이벤트는 KST 태그 시각 날짜의 시작~종료일 익일 자정 미만으로 조회합니다.
- limit 1~500, offset 0 이상. sort_by는 allowlist 방식이며 정렬 키는 원본 숫자/날짜,
  NULL은 양 방향에서 마지막, 동점은 ID 순서 고정. 기간 집계는 LIMIT/OFFSET 적용 이전입니다.
- 개별 직원의 전체 누적 통계: employee_id만 입력하고 기간 생략.
- 현재 저장된 직원 이름/사번/소속 정보와 결합합니다. 퇴직/논리 삭제된 직원의 과거 출퇴근 내역도
  보존 및 조회합니다. 과거 시점의 이름/소속 스냅샷이 아닌 점에 유의하십시오.
- KST 고정 UTC+09:00: 기존 직원용 AttendanceService의 시간대 제약과 동일합니다.

### 근무시간

```
gross_seconds = check_out_at - check_in_at
break_seconds = SUM(해당 record_id의 break_records.duration_seconds)
worked_seconds = gross_seconds - break_seconds
```

v_attendance_summary가 record_id별 사전 집계하므로 1:N 휴게 JOIN으로 체류시간이
증가하지 않습니다. 저장된 실제 휴게 기록을 조회하며 예정 휴게시간을 자동 차감하지 않습니다.
시각 미등록 휴게(분량만 저장)는 untimed_breaks로 구분합니다.
초 단위를 유지하며 HTML/GUI가 아닌 텍스트 HH:MM:SS 및 익일 표기와 정렬용 숫자를 제공합니다.
미종료 기록의 체류/순근무시간은 None, 표시 '—'. 임의로 현재까지의 근무시간을 확정하지 않습니다.
비정상 휴게의 순근무시간도 None. 정상 완료 합계와 관리자 확정 완료 합계를 별도 제공합니다.

### 상태 분류 (DB 변경 없이 조회 시 계산)

| 조회 상태 | 조건 | 집계 포함 |
|---|---|---|
| COMPLETED | 유효한 실제 종료 기록 | O |
| OPEN | 퇴근 미기록, 기존 기준시간 이내의 진행 중 근무 | X |
| LONG_OPEN | 퇴근 미기록, 기준시간 초과 | X |
| REVIEW | DB REVIEW, 시간 이상, SUSPECT 증거, 휴게 이상, 미확정 장시간 종료 등 | X |
| VOID | DB VOID | X |

우선순위: VOID → 저장 REVIEW → 비정상 시각 → SUSPECT → 비정상 휴게 →
기준 초과 OPEN → 일반 OPEN → 미확정 장시간 완료 → 정상 완료.
기준시간은 기존 app_settings.review_session_max_seconds (기본 57,600초=16시간).
기존 출퇴근 Service의 정책과 동일하게 **초과(>)** 기준이며 법정 근로시간 상한이 아닙니다.
관리자가 이미 확정한 장시간 종료 기록은 다른 이상이 없는 경우 정상 완료로 유지합니다.
저장 상태(persisted_status), 표시 상태(status), 표시 사유(status_reason), 확정 여부(confirmed)를 분리합니다.
RFID 이벤트의 검토 이력 건수는 명시적 attendance_event_reviews 관계만 표시합니다.
기존 RFID 예외 이벤트가 실제 근무에 대한 FK를 가지지 않는 경우 시간을 근거로 임의 연결하지 않습니다.
근무일수는 유효 완료 레코드의 고유 직원+work_date 수, 총 근무시간은 유효 완료 기록만 합산합니다.
해당 조회 범위 내 모든 상태의 레코드 수는 별도로 제공합니다.
이 계산은 원시 근태 조회 통계이며 급여 확정/개근/지각/결근 판정이 아닙니다(STEP 23~25).

### 권한 및 데이터 보호

- 조회 요청마다 기존 세션, 활성 계정, role, branch 재검증.
- 정상/예외 이벤트 목록과 기본 상세에서는 UID 끝 4자리만 노출.
  길이 4 이하 또는 비정상 UID는 전체 마스킹.
- SUPER_ADMIN도 명시적 reveal_uid=True 요청 전에는 UID 원문을 얻지 않습니다.
  일반 관리자는 원문 조회 거부 후에도 로그인을 유지합니다.
- 실제 원문은 상세 조회의 별도 필드에만 포함되며 repr에서 제외됩니다.
  향후 GUI에서는 원문을 일반 로그, 캐시, Excel에 넣지 않도록 합니다.
- RFID 처리의 고정 사유코드는 제공하되 임의 자유입력/미등록 사유는 OTHER_REVIEW_REASON으로 제한.
- 이벤트 직원은 그 이벤트의 assignment_id로 연결(현재 카드 보유자 사용 금지).
  미등록/미할당 등의 직원 정보가 NULL인 행도 LEFT JOIN을 통해 표시합니다.
- 조회 전체를 기존 인증 기반 read-only SQLite transaction에서 수행합니다.
  복수 질의로 전 페이지 합계를 반환하더라도 같은 트랜잭션 시점 유지.
- Business 테이블에 SQL INSERT/UPDATE/DELETE 하지 않습니다. 인증 실패 및 세션 종료는
  기존 인증 정책대로 보안 감사 로그가 남을 수 있습니다. UID 원문 조회 GUI 감사 로그 확장은 PART 3에서 검토.
- 신규 패키지, DB 스키마, 직원용 CLI/GUI, 기존 출퇴근 쓰기 Service 변경 없음.

## Commit

```powershell
git add app/models/attendance_query.py app/repositories/attendance_query_repository.py app/repositories/attendance_event_query_repository.py app/services/attendance_query_policy.py app/services/attendance_query_service.py tests/test_admin_attendance_query.py STEP21_PART1_README.md STEP21_PART1_TEST_RESULTS.txt
git commit -m "feat(attendance): add authenticated read-only attendance queries and statistics"
```
