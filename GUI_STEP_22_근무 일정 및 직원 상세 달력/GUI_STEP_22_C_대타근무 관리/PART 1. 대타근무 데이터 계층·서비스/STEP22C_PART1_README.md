# STEP 22-C PART 1 · 대타근무 데이터 계층과 서비스

STEP 22-B PART 3 적용본 위에 프로젝트 루트 기준으로 병합하는 패치입니다. 로컬 수정은 먼저 커밋하거나 별도 보관하세요. DB 파일, 실행 파일, 설정 파일, 개인 정보는 포함하지 않습니다.

## 적용 순서

1. 자동 실행을 포함해 같은 DB를 사용하는 직원용 CLI·GUI, 관리자 GUI, DB 편집기와 백업 작업을 종료합니다. 프로젝트 루트에서 패치 폴더 구조를 유지해 병합합니다.
2. 아래 명령으로 개발 DB를 검사합니다. schema=9이면 적용하고, schema=10이면 이미 적용된 상태입니다. 오류가 나오면 중단합니다.

```powershell
python -m scripts.migrate_substitutions --db data/attendance_dev_test.db --check
```

3. v9에만 아래 명령으로 적용합니다. 사전 백업 경로가 PRE_MIGRATION_BACKUP으로 출력됩니다. 같은 폴더의 독립 백업 파일은 보관하세요. 잠금·백업·DDL·검증 실패 시 원인을 확인한 후 재시도합니다.

```powershell
python -m scripts.migrate_substitutions --db data/attendance_dev_test.db --apply
python -m scripts.migrate_substitutions --db data/attendance_dev_test.db --check
```

4. schema=10 확인 후 실행합니다. 이번 단계는 기존 달력의 데이터와 서비스 API까지 포함합니다. 대타 입력 화면은 PART 2, 양쪽 달력의 배지와 빠른 등록은 PART 3입니다.

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

기존 v9 DB는 종전 기능을 사용할 수 있습니다. 운영 DB 전환은 별도 작업입니다. v10 DB를 쓰는 기존 직원용 EXE는 패치된 소스로 재빌드하고 외부 설정의 DB·지점·단말기를 확인하세요. schema_v10.sql은 빈 DB 전용입니다. 기존 DB에 직접 실행하거나 user_version만 올리지 마세요. v9로 돌아가려면 프로그램을 모두 종료하고 현재 DB를 별도 보존한 뒤 사전 백업을 별도 경로에서 검증하고 이전 코드와 함께 사용하세요. 백업 시점 이후 변경은 백업에 들어 있지 않습니다.

## 서비스 호출

로그인 중인 AdminSessionAccess와 원래 정상 일정의 schedule_id를 사용합니다. 아래는 Python 연동 예시입니다.

```python
from dataclasses import replace
from app.models.substitution import SubstitutionInput
from app.services.substitution_service import SubstitutionService

svc = SubstitutionService(access)
state = svc.load(original_schedule_id)
cmd = SubstitutionInput(employee_id=employee_id, workplace_code="SS_GN1",
                        reason_code="PERSONAL", start="15:00", end="21:00",
                        pause="18:00", resume="18:30")
preview = svc.preview(state, cmd)
# 입력한 범위가 원래 일정 안에 있을 때만 저장 가능
state = svc.register(state, cmd)
key = state.history[-1].substitution_id
changed = replace(cmd, end="20:30")
state = svc.modify(state, key, changed, reason="종료 시간 변경")
key = state.history[-1].substitution_id
state = svc.replace(state, key, replace(changed, employee_id=another_employee_id), reason="담당자 교체")
state = svc.cancel(state, state.history[-1].substitution_id, reason="원래 근무자 복귀")
history = svc.search(employee_id=employee_id, start_date="2027-01-01", end_date="2027-01-31")
```

- 수정·교체 미리보기는 preview(state, cmd, substitution_id=key)로 호출합니다. 기존 연결 취소와 신규 등록은 한 트랜잭션입니다. 변경마다 반환된 최신 스냅샷을 사용합니다. 충돌 시 재조회 후 다시 확인합니다.
- 원래 일정은 PLANNED·CONTRACTED, 대타는 별도 MANUAL·EXTRA 일정과 ACTIVE 연결입니다. 원본 근로계약, 정상 일정, RFID, 결근 판정, 급여 데이터는 변경하지 않습니다. 종료 시각과 다음 시작 시각이 같으면 연속 배정 가능합니다.
- 시작·종료를 모두 생략하면 원래 전체 구간을 사용합니다. 대타 휴게 시작·종료를 모두 생략하면 0분입니다. 익일 시작 구간은 work_date에 실제 시작일을 YYYY-MM-DD로 명시합니다. 계약은 각 일정의 KST 시작일 기준입니다. 종료가 다음 날이면 그날의 확정 급여와 근태 보호도 검사합니다.
- 원래 휴게가 분량만 있는 과거 일정은 부분 대체 시 남은 순근무시간을 None으로 둡니다. CalendarStatistics의 normal_net_seconds, extra_net_seconds, substitute_net_seconds로 분리 집계합니다. 일반 달력의 소속 필터는 인사정보 기준입니다.
- 같은 로그인 지점 안에서 소속이 다른 직원도 가능합니다. 실제 근무지는 SS_GN1, SS_GN2, BT_GN1, BT_GN2 중 선택합니다. 다른 근무지도 시간 충돌 검사에 포함합니다.
- PERSONAL, ILLNESS, LEAVE, SHORTAGE, OTHER 중 선택하며 OTHER는 상세 사유가 필수입니다. 상세 사유는 최대 500자, 수정·교체·취소 사유는 필수 1~300자입니다. 자유 입력은 연결 테이블에 평문 보존되므로 민감한 상세 정보는 최소화하세요. 조회 모델과 감사 로그에는 자유 입력을 넣지 않습니다. v9 이력의 신규 필드는 NULL입니다.
- v10 신규 연결은 SubstitutionService로 작성합니다. 구형 v9 직접 연결 메서드는 새 필수 정보가 없어 v10에서 차단됩니다. 일반 일정 편집으로 연결된 대타를 변경하지 마세요.

## 검증

```powershell
python -m unittest discover -s tests -p "test_admin_substitution_core.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

자동 테스트는 임시 DB를 사용합니다. 실제 결과는 STEP22C_PART1_TEST_RESULTS.txt에 수록했습니다.
