# STEP 13 — 관리자 감사 로그 공통 기능

## 설치

STEP 01~12가 적용된 프로젝트 루트에서 ZIP을 풀고 동일 경로 파일을 덮어쓴다.
Python 3.12+, 표준 라이브러리만 사용한다. 기존 SQLite schema_v1.sql의
audit_logs와 수정·삭제 방지 트리거를 그대로 사용하므로 마이그레이션이 필요 없다.
운영 DB 초기화나 seed 실행은 하지 않는다.

## 구조 및 역할

- app/models/audit.py: AuditActor, AuditLog 모델.
- app/repositories/audit_repository.py: DB INSERT/SELECT, 허용된 대상 및 컬럼 스냅샷.
- app/services/audit_service.py: 행위자 검증, 트랜잭션, 변경 전후 비교, 감사 로그 공통 처리.
- scripts/release_clock_hold.py: STEP 11 시간 이상 차단 해제를 공통 기능에 통합.
- scripts/inspect_audit_logs.py: 지점별 감사 로그 조회 전용 CLI.
- tests/test_audit_service.py: 신규 테스트.

STEP 12 attendance.log/error.log는 운영 및 장애 분석용이고, audit_logs는 관리
작업의 DB 이력이다. RFID 정상 태그마다 관리자 감사 로그를 중복 생성하지 않는다.
원본 태그는 기존 attendance_events에 저장된다.

## 업무 서비스에서 사용

아래는 이미 검증된 로그인 세션의 관리자 ID, 지점 ID, 변경 대상과 같은 연결의
conn을 받은 업무 서비스 내부에서 사용할 예시다. 이번 STEP은 로그인 기능을
구현하지 않으며, 단순히 ID를 넣는 것은 인증이 아니다.
직원 상태 변경의 유효성(예: 진행 중 근무 여부)은 호출 업무 서비스가 검증해야 한다.

    from app.models.audit import AuditActor
    from app.services.audit_service import AuditService

    audit = AuditService(conn, branch_id, AuditActor.admin(authenticated_admin_id))
    with audit.transaction():
        with audit.track("employees", employee_id, "UPDATE", "직원 상태 변경"):
            conn.execute(
                "UPDATE employees SET status=? WHERE employee_id=? AND branch_id=?",
                ("INACTIVE", employee_id, branch_id),
            )

관리자 작업과 감사 로그 INSERT가 같은 트랜잭션에서 COMMIT/ROLLBACK된다.
track() 내부는 SAVEPOINT로 보호되어 감사 INSERT 실패 시 해당 변경도 취소된다.
실제 DB 값을 읽어 변경 전후 스냅샷을 생성하며, 변경 없음 역시 거부한다.
기존 업무 트랜잭션이 있으면 audit.transaction() 대신 그 트랜잭션 안에서
audit.track()을 사용한다. 이미 활성화된 트랜잭션과 foreign_keys=ON이 필요하다.
track 내부에서 직접 commit/rollback하거나 추적 대상 이외의 행을 변경하지 않는다.
여러 행을 수정하면 하나의 외부 트랜잭션에 행별 track을 사용한다. 호출자가
예외를 숨기고 다른 변경을 커밋하지 않도록 전체 업무의 성공 여부를 관리해야 한다.
내부 Repository.append()를 직접 호출하지 않고 AuditService를 사용한다.

지원 행위:
CREATE, UPDATE, ASSIGN, RETURN, VOID, CONFIRM, REVIEW, FINALIZE, ADJUST,
CLOCK_HOLD_RELEASE.
행위별 업무 정책은 호출 서비스가 검증한다. 물리 삭제는 시간 차단 설정의
전용 해제 작업을 제외하고 허용하지 않는다.

대상: employees, rfid_cards, card_assignments, attendance_records,
attendance_event_reviews, break_records, employment_terms, work_schedules,
work_day_status, weekly_allowances, payroll, payroll_items, devices,
admin_users, branches, app_settings.
app_settings는 기존 등록된 키 및 장치별 clock_hold만 지원한다.
지점 소속 행은 다른 지점에서 추적할 수 없다. admin_users 및 일반 app_settings는
전역 데이터이며 감사 로그의 branch_id는 작업 맥락을 표현한다.

## 조회 (STEP 10 테스트 DB 예시)

    python -m scripts.inspect_audit_logs --db data/attendance_hardware_test.db --branch-code TEST-BR-001

변경 전후 값 및 사유까지 출력하려면 --details를 추가한다.
예를 들어:

    python -m scripts.inspect_audit_logs --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --table employees --action UPDATE --limit 20 --details

선택적 필터: --table, --target-id, --action, --admin-id, --actor-type ADMIN/SYSTEM,
--start-at(UTC Unix 초 이상), --end-at(UTC Unix 초 미만), --limit(1~500),
--offset(0 이상), --details.
JSON Lines 형식, 기본 100개, 상세 값 제외. 읽기 전용 연결.
created_at은 기존 스키마의 UTC Unix 초, created_kst는 KST 표시.
같은 초에는 UUID 역순으로 정렬하므로 실제 발생 순서를 보장하지 않는다.
offset 조회 중 신규 로그가 추가되면 페이지 결과가 이동할 수 있다.

STEP 11 시간 차단 해제는 기존 명령과 확인 절차를 그대로 유지한다.
CLI를 종료하고 OS 시각과 의심 근무 기록 검토 후에만 아래 명령을 실행한다.

    python -m scripts.release_clock_hold --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --reason "시각 확인 및 검토 완료" --confirm-checked

이 로컬 복구 작업은 로그인된 관리자 ID가 없으므로 SYSTEM으로 기록한다.

## 보안·운영 제약

- 관리자 ID 존재 여부 및 활성 상태는 검증하지만 로그인, 지점별 권한/역할 인증은
  이후 단계의 책임이다. 조회 CLI도 OS 파일 접근 권한이 전부이며 관리자 로그인은 없다.
- AuditService API를 경유한 작업만 기록된다. 직접 SQL, 다른 서비스, 미추적 행,
  외부 파일 변경을 모두 자동 감시하지 않는다.
- 수정/삭제 차단 트리거는 일반 SQL UPDATE/DELETE를 막지만 운영체제나 DB 파일의
  높은 권한을 가진 사용자의 변조까지 막지는 못한다.
- 허용 컬럼만 저장한다. 비밀번호 해시, RFID 원본 UID, 이름, 전화번호, 자유 입력
  메모, 급여 계산 원본 JSON 등은 값 대신 변경 컬럼명만 기록한다. 사유는 1~500자
  자유 텍스트여서 자동 비밀 탐지 기능이 없다. 사유 및 코드에 비밀값이나 불필요한
  개인정보를 넣지 않는다. 허용된 직원 ID, 근무 시각, 급여 금액 등도 민감할 수
  있으므로 DB와 상세 출력의 접근을 제한한다.
- 감사 로그 자체는 자동 삭제/로테이션하지 않는다. DB 백업과 보존 정책은 다음 단계.
- 감사 시각은 로컬 시스템 시각을 바탕으로 저장되며 외부 신뢰 시각을 보장하지 않는다.
- 이번 STEP은 직원/급여 등 실제 관리자 업무 CRUD 또는 GUI를 새로 구현하지 않는다.
  향후 관리자 기능에서 공통 AuditService에 연결해야 한다.

## 테스트

    python -m unittest discover -s tests -p test_audit_service.py -v
    python -m unittest discover -s tests -v

기존 86 + 신규 23 = 109개 자동 테스트 통과.
SQLite 파일 기반 테스트에서 ADMIN 직원 상태 변경 및 SYSTEM 시간 차단 해제
2건 저장, 상세 CLI 조회, integrity_check=ok, foreign_key_check=0건, 차단 설정 제거 확인.
Linux 환경에서 수행했으며 실제 Windows USB RFID 및 음향 장치 테스트는 별도로 필요하다.
ZIP에는 테스트 DB, 운영 DB, 로그나 캐시를 포함하지 않는다.
