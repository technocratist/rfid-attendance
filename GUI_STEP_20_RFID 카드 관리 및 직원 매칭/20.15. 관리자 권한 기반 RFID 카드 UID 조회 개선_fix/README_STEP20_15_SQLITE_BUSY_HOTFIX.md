# STEP 20.15 – 인증 DB 쓰기 진입 SQLITE_BUSY Hotfix

## 적용 대상
STEP21 PART4 인증 트랜잭션 진입 Hotfix와 STEP20.15 카드 UID 권한 패치가 적용된 v8 프로젝트.
프로그램/테스트를 종료하고 기존 파일을 백업한 후 프로젝트 루트에 압축 해제하여 덮어쓴다.
DB 파일이나 스키마 변경 없음. STEP20.15 UID 권한 파일 및 PART3 잠금 패치 변경 없음.

## 수정 내용
- 인증 DB 쓰기 진입에서 SQLITE_BUSY(5), SQLITE_BUSY_RECOVERY에 한해 재시도 시작 허용 시간을 2초에서 8초로, 최대 3회에서 10회로 확대한다.
- BEGIN IMMEDIATE의 대기를 남은 예산에 맞게 제한하며 업무 SQL 실행 전에 기존 busy_timeout=5000을 복원한다.
- get_connection 자체의 연결/설정 대기나 OS 스케줄링은 별도이므로 전체 경과 8초를 엄격히 보장하지 않는다.
- Windows의 SQLITE_IOERR_TRUNCATE(BEGIN 단계에 한정) 기존 재시도 정책(최대 3회, 2초)은 유지한다.
- 업무 SQL, 인증/권한 검증, commit, rollback은 재시도하지 않는다. 일반 IOERR나 LOCKED 등 다른 오류로 범위를 확대하지 않는다.
- 실패 진단에 phase, attempts, elapsed_ms를 기록한다. 개인정보, UID 등 원래 예외 메시지는 기록하지 않는다.
- 기존 동시성 테스트는 수정하지 않았다. 이전 auth 진입 테스트의 한도 검증을 갱신하고 카드 동시성 테스트를 추가했다.

## 테스트 실행 (프로젝트 루트, Windows)
```
python -m unittest discover -s tests -p "test_admin_auth_transaction_entry.py" -v
python -m unittest discover -s tests -p "test_admin_card_state_integrity.py" -k test_concurrent_duplicate_registration_and_assignment -v
python -m unittest discover -s tests -p "test_admin_*card*.py" -v
python -m unittest discover -s tests -p "test_admin_account_management.py" -v
python -m unittest discover -s tests -v
```

## 검증 결과
- Linux의 확보한 소스 환경: 인증 진입 12/12 통과(실제 쓰기 잠금 5초 이후 해제 포함).
- 관리자 계정 관리 테스트: 35건 실행, 32건 통과, GUI 3건 스킵.
- v8 + STEP20.15 실제 카드 서비스 독립 테스트: 1건 통과. 각 경쟁 스레드마다 4번의 BUSY를 주입한 후 실제 등록/할당을 경쟁시키고 중복 방지 및 DB 무결성을 검사했다.
- 기존 전체 카드 테스트는 로컬 프로젝트 전체 소스가 없어 동일하게 실행하지 못했다. Windows에서의 사용자 원본 실패 재현 및 통과는 미확인이다.
- 재발 시 전체 traceback의 auth_db_stage, sqlite_errorcode, phase, attempts, elapsed_ms를 공유한다. 장시간 잠금 및 외부 프로세스 충돌은 여전히 실패할 수 있다.
