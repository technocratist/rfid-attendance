# STEP20.15 – 같은 프로세스의 인증 DB 쓰기 직렬화 Hotfix 2

## 전제 및 적용 방법
- 적용 대상: STEP21 PART4 인증 트랜잭션 진입 Hotfix와 STEP20.15 UID 권한 및 SQLITE_BUSY Hotfix 적용 상태의 v8 프로젝트.
- 실행 중인 관리자/직원 프로그램 및 테스트를 종료하고, 기존 파일을 백업한 다음 프로젝트 루트에 압축을 풀어 기존 파일을 덮어쓴다.
- 새 모듈과 수정된 두 서비스를 모두 적용해야 한다. DB 파일 수정, 마이그레이션, WAL 파일 삭제, 스키마 변경 불필요.
- 원본 실패 테스트, 카드 UID 권한, 카드/직원 배정 제약 및 직원용 CLI/GUI 코드는 변경하지 않았다.

## 확인된 현상과 변경 방향
실제 Windows 로그: auth_db_stage=write_entry; sqlite_errorcode=5; phase=begin; attempts=2; elapsed_ms=8294.
BEGIN IMMEDIATE 단계에서 SQLite가 BUSY를 반환했다. 어느 연결/프로세스가 잠금을 보유했는지, Windows OS/파일시스템이 원인인지 이 로그만으로 확정할 수 없다.
원본 테스트는 별도의 임시 DB에 대해 서로 다른 AuthService 인스턴스 두 개로 쓰기를 경쟁시킨다. 단순 대기 시간 확대 대신 관리되는 쓰기를 같은 프로세스 안에서 DB 경로 단위로 순차 처리한다.

- app/database/auth_write_gate.py 신설: 정규화된 DB 경로 단위, 프로세스 로컬 Condition 기반 진입 제어. 동일 스레드 중첩 쓰기 거부, 시간 제한, finally로 해제, 사용 완료 경로 상태 제거.
- app/services/auth_service.py: 연결 열기 이전부터 BEGIN IMMEDIATE, 검증, 업무 SQL, commit/rollback, close 완료까지 게이트 유지. 읽기 및 다른 경로 DB는 별개. 기존 8초 진입 예산에 게이트 대기도 포함한다. get_connection 내부 대기 및 OS 스케줄링을 포함한 전체 시간이 정확히 8초라는 보장은 아니다.
- app/services/auth_audit.py: 세션 종료 감사 로그도 동일 게이트에 참여. 기존 best-effort와 세션 무효화 의미 유지. 게이트 대기 최대 1초, SQLite 대기는 기존 최대 1초(연결 초기화 별도).
- 다른 프로세스와 직접 SQLite를 사용하는 비관리 경로는 기존 SQLite 트랜잭션 잠금 및 유일성 제약으로 보호된다. 프로세스 로컬 게이트가 전역 DB 잠금을 대신하지 않는다.
- 업무 SQL 및 commit 재시도 금지, 기존 BUSY/RECOVERY 및 제한적인 Windows TRUNCATE 재시도 유지.
- 실패 진단: write_gate(reason=timeout/nested_writer), write_entry(gate_wait_ms 포함)를 구분한다.

## 적용 순서 및 Windows 검증
```
python -m unittest discover -s tests -p "test_admin_auth_write_gate.py" -v
python -m unittest discover -s tests -p "test_admin_card_state_integrity.py" -k test_concurrent_duplicate_registration_and_assignment -v
python -m unittest discover -s tests -p "test_admin_card_write_gate.py" -v
python -m unittest discover -s tests -p "test_admin_*card*.py" -v
python -m unittest discover -s tests -p "test_admin_auth_transaction_entry.py" -v
python -m unittest discover -s tests -p "test_admin_account_management.py" -v
python -m unittest discover -s tests -p "test_admin_auth_audit.py" -v
python -m unittest discover -s tests -v
```

- 원본 동시 등록/배정 경쟁 테스트는 그대로 유지한다.
- 독립적인 비모의 v8 카드 테스트에서 양쪽 스레드 결과를 수집하며, 10회씩 등록 및 배정 경합, 유일성·감사 로그·DB 무결성을 검증한다. 전체 카드 회귀 테스트에 이 1건이 추가된다.
- 재발하면 단독 실행 결과와 전체 카드 회귀 결과를 구분해 공유한다. 특히 write_gate / write_entry, phase/attempts/elapsed_ms/gate_wait_ms, 새 카드 테스트의 양쪽 worker_index 예외 정보를 확인한다.
- write_gate timeout: 같은 프로세스 내 관리되는 쓰기가 종료하지 못한 경우. write_entry BUSY: 게이트 획득 후에도 SQLite 수준에서 실패한 경우로 외부/비관리 연결 및 SQLite/파일시스템 조사 필요. 단순히 timeout을 다시 늘리지 않는다.
- 원본 전체 프로젝트가 없으므로 현재 패치를 사용자 Windows 전체 회귀 테스트에서 검증했다고 주장하지 않는다. 원본 테스트 및 통합 테스트는 전달된 전체 프로젝트에서 검증 필요.

## Linux 확보 소스 검증
Python 3.12.16 / SQLite 3.55.0:
- 인증 게이트 6건, 기존 진입 재시도 12건, 인증 감사 18건 모두 통과.
- 계정 관리·비밀번호 변경·세션·역할·로그인·등록 등 183건 시도: 168건 통과, GUI 13건 스킵, 2건 소스 의존 불일치 오류.
- 별도 인증 통합 테스트 모듈 import 실패 1건 포함 총 3건은 이전 Hotfix 소스에서도 동일하게 재현되는 검증 환경의 기존 문제(today_kst, cli_deployment 및 AttendanceService.process action 인수 불일치).
- 원본 테스트 모듈 실행 불가. 독립 v8 카드 무모의 경쟁 테스트 6회 실행(각 10라운드, 총 등록 60회·배정 60회 경합) 전부 통과. 기존 4회 BUSY 주입 테스트 1건도 통과.
- Windows 전체 프로젝트 재현·통과는 미확인.
