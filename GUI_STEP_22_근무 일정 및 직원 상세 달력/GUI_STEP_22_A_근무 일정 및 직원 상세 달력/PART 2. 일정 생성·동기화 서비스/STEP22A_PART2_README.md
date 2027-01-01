# STEP 22-A PART 2 — 일정 생성·동기화 서비스

## 적용 전제
STEP 22-A PART 1 패치를 적용한 SQLite v9 프로젝트. 이번 패치는 스키마 변경, 추가 패키지 설치, DB 초기화, 직원용 EXE 재빌드가 필요하지 않습니다. 기존 DB 및 설정 파일은 포함하지 않습니다. 운영/테스트 DB를 덮어쓰지 마십시오. 적용 전 소스 커밋 및 DB 백업 권장.

## 개발 범위
- 22.3-A: 계약의 고정 근무 요일별 시간표(기존 공통 시간표 포함), 변동근무 날짜별 시간표에서 정상 일정 생성. 기존 fixed_totals 재사용. 근무 시작일 귀속, 휴게 시작/종료 구간, 익일 종료, 일요일→월요일 및 계약 경계 충돌 검사.
- 22.3-B: 과거 기존 일정, 실제 출퇴근 기록(미종료 포함), 검토 근태/이벤트, 확정 급여, ACTIVE 대타 연결 보호. 수동/기존 레거시 일정 보존.
- 22.7-A: 유효 계약 및 입사/퇴직 범위 안의 예정 정상근무 자동 생성. 동일한 일정을 반복 생성하지 않음. 읽기 전용 미리보기, 승인된 미리보기 재검증 및 생성 API.
- 22.8-A: 계약 등록·정정·조건 변경·갱신과 자동 일정 동기화/감사 로그를 동일 SQLite 쓰기 트랜잭션에 포함. 변경되는 일정은 기존 행 CANCELLED 및 새 UUID 행 생성. 실패 시 전체 롤백.
- 22.8-B: 입사일/퇴직일 변경 및 논리적 직원 삭제 시 범위 밖 자동 일정 취소. 수동 일정이나 보호 일정 충돌 시 저장 차단 및 검토 요청. 과거 근태/급여 보존.
- 22.T-B: 실제 v9 임시 DB 기반 단위·통합 테스트. v8 기존 계약 동작 회귀 확인.

## 기간 및 보존 정책
- 기준 시간대 KST. 계약 effective_to는 exclusive(기존 DB 정책), 퇴직일은 inclusive.
- 자동 생성은 오늘 또는 미래 계약 시작일부터 최대 366일(계약 마지막 근무일 초과 금지). 장기·무기계약은 명시적으로 기간을 확장 가능. 이미 생성된 미래 일정은 기본 범위 밖이어도 계약 변경에 맞게 재검증. 기간 밖에 아직 없던 일정은 사용자 요청으로 추가 생성.
- 기존 과거 일정을 자동 수정·취소하지 않음. 명시적인 과거 누락 일정 생성은 보호 사실이 없는 경우에만 허용.
- 근무조건 미확정이거나 구체적인 시간표가 없는 계약은 일정을 추측하여 생성하지 않음.
- 실제 기록/검토/확정 급여와 충돌하는 변경 요청은 보수적으로 전체 차단. 수동으로 등록한 일치 일정은 사용하되 자동 생성 소유로 변경하지 않음. 수동 정상 일정이 다르거나 다른 근무와 시간이 겹치면 차단. 대타·수동 예외의 편집 UI는 향후 단계.
- 수동/보호 일정 검토 및 정정 작업은 향후 관련 단계(22-B/C, 23)에서 수행. 강제 우회용 SQL을 사용하지 않음.
- 기존 계약 GUI에서도 v9에서 자동 동기화가 실행. 단, 신규 요일별 편집, 생성 미리보기 화면, 기존 계약 전체 일괄 생성은 PART 3 범위.
- v8 이하의 기존 계약 등록/수정 동작은 유지하며 일정 생성 API는 v9 전용.

## 주요 API (인증된 AdminSessionAccess 사용)
```python
service = ScheduleGenerationService(access)
plan = service.preview(employee_id, "2027-01-01", "2027-01-31")
print(plan.counts, plan.can_apply)
if plan.can_apply:
    result = service.apply(employee_id, "2027-01-01", "2027-01-31", expected=plan)
```
`EmploymentTermService.preview_register/preview_update/preview_change/preview_renew`는 기존 계약 입력 검증을 재사용하고 예상 변경 내용을 반환합니다. 해당 register/update/change/renew의 expected_preview에 전달할 수 있습니다. 세션/지점·현재 계약/일정 상태를 실제 쓰기 트랜잭션에서 재검증하므로 미리보기 이후 데이터가 바뀌면 재조회해야 합니다.

## Windows 수동 확인
프로젝트 루트에 ZIP의 디렉터리 구조대로 덮어쓰고 실행.

```powershell
python -c "import sqlite3; from contextlib import closing; from app.database.connection import get_connection; p='data/attendance_dev_test.db'; c=get_connection(p,read_only=True); print('schema:',c.execute('PRAGMA user_version').fetchone()[0]); c.close()"
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

1. 관리자로 로그인 후 테스트 직원의 신규 고정근무 계약에 미래 날짜/요일/근무시간/휴게 구간을 등록. DB에서 GENERATED / PLANNED 일정 확인.
2. 동일 계약 정보 정정 시 불변 일정에 중복이 생기지 않는지 확인.
3. 미래 적용일로 조건 변경/갱신하고 새 일정은 PLANNED, 바뀐 기존 일정은 CANCELLED인지 확인.
4. 실제 출퇴근/검토 기록이 존재하는 날짜의 변경은 차단되는지 확인.
5. 테스트 직원의 퇴직일 변경 후 퇴직일 이후 자동 일정이 취소되는지 확인. 수동/보호 일정 충돌 시 변경 자체가 거절됨.
6. 관리자 감사 로그에서 employment_terms 및 work_schedules의 등록/변경 이력 확인. 기존 화면에서 work_schedules 전용 업무 유형이 미지원일 수 있으며, PART 3에서 표시 연동할 예정.

```powershell
python -c "from app.database.connection import get_connection; c=get_connection('data/attendance_dev_test.db',read_only=True); print([tuple(r) for r in c.execute('SELECT source,status,COUNT(*) FROM work_schedules GROUP BY source,status')]); c.close()"
python -m unittest discover -s tests -p "test_admin_schedule_sync.py" -v
python -m unittest discover -s tests -p "test_admin_work_schedule_storage.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

실제 운영 DB의 일정 자동 생성은 관리자 계약 저장 또는 인증된 생성 API 호출 이후 발생합니다. 패치를 배치하는 것 자체로 기존 DB 데이터가 수정되지는 않습니다.

## Commit
```powershell
git commit -m "feat(schedule): generate and synchronize contract-based work schedules atomically"
```
