# STEP 21 PART 4 — 관리자 인증 DB 쓰기 진입 안정화
적용 대상: STEP 21 PART 4 적용된 프로젝트. 기존 STEP 19.1~19.3 auth_service.py
(사용자 traceback 74, 112, 338행과 일치) 기준. 운영 DB, SQLite v8 스키마,
직원용 CLI/GUI, 이전 카드 잠금 hotfix 파일은 변경하지 않는다.

## 진단
test_two_admins_self_disable_at_once_only_one_succeeds 오류는 _db_connection
context manager 진입 중 AuthUnavailable로 변환되었다. 업무 SQL 또는 최종
관리자 보호 조건의 실패가 확인된 것은 아니다. 원본 SQLite 오류 코드가
기존 서비스에서 숨겨져 실제 Windows 오류는 확정하지 못했다.
SQLite busy_timeout=5000 및 이전 Windows WAL truncate 연결 retry는 유지한다.

## 변경
- 인증 쓰기 연결 및 BEGIN IMMEDIATE 획득 시, 빠르게 반환된 SQLITE_BUSY,
  SQLITE_BUSY_RECOVERY, Windows BEGIN 단계 SQLITE_IOERR_TRUNCATE만 제한적으로
  재시도한다. 기존 connection open의 TRUNCATE 재시도는 그대로 유지한다.
- 각 실패 연결을 먼저 닫고 새 연결을 연다. 최대 추가 3회, 대기 0.05/0.10/0.20초.
  2초 이내의 빠른 실패에만 추가 재시도를 허용한다. 정상 5초 busy timeout
  소진 후에는 반복하지 않는다. 이미 시작한 연결 호출은 자체 busy timeout을 따르므로
  2초는 총 DB 처리 시간의 상한이 아니라 추가 재시도 시작 조건이다.
- 스키마 검사/업무 SQL/COMMIT/읽기 실패는 이 재시도 로직의 대상이 아니다.
- AuthUnavailable의 기존 표시 메시지 유지, traceback에 안전한 단계와 SQLite 숫자
  오류 코드만 note로 기록. 원본 예외 문자열, SQL, DB 경로, 자격 증명은 출력하지 않는다.
- 마지막 활성 관리자 보호, v8 최고 관리자 보호 및 세션 재검증, 감사 기록 원자성 유지.
- 기존 실패 테스트의 기대값을 완화하지 않음. 신규 회귀 9개 추가.

## Linux 검증
저장된 단계별 소스로 인증 관련 테스트 환경을 재구성(운영 DB 미사용).
- 원래 실패 테스트: 패치 전 Linux 1회 성공; 패치 후 10회 반복 성공.
- 패치 후 동시 자기/상호 비활성화: 2개 성공.
- 신규 오류 주입 및 v8 권한 테스트: 9/9 성공.
- 기존 관리자 계정, 세션 및 DB 연결 회귀 + 신규 테스트, 인증 감사 테스트:
  중복 제외 102개 (96 성공, 6 실제 GUI 환경 부재로 skip, 최종 오류 없음).
  첫 실행 감사 모듈 로드에 재구성 작업공간에서 누락된 scripts/windows_autostart.py가
  원인이었고, 원본 스크립트를 복원 후 감사 모듈 18/18 통과.
- Windows 원본 SQLite 오류 재현 및 전체 1413개 Windows 테스트 미실시.

## 적용 및 Windows 검증
관리자 GUI 종료 후 프로젝트 루트에 압축을 풀어 두 Python 파일을 적용.
PowerShell:
python -m unittest discover -s tests -p "test_admin_auth_transaction_entry.py" -v
python -m unittest discover -s tests -p "test_admin_account_management.py" -v
python -m unittest discover -s tests -p "test_admin_session.py" -v
python -m unittest discover -s tests -p "test_admin_auth_audit.py" -v
python -m unittest discover -s tests -v

신규 테스트 9개가 추가되어 원래 1413개 기준 전체 1422개 예상.
오류가 재발하면 traceback 마지막의 auth_db_stage와 sqlite_errorcode를 함께 보고.
SQLite 진단 코드가 없는 다른 예외는 기존 fail-closed 정책대로 처리.
