# STEP 16.3.6 — Windows SQLITE_IOERR_TRUNCATE 추가 수정

## 증상
Windows에서 강제 종료 테스트의 최초 DB 재연결이 실패:
- SQLite extended error 1546 (SQLITE_IOERR_TRUNCATE)
- 연결 초기화 PRAGMA synchronous=FULL 또는 최초 DB 조회에서 발생
- 기존 mode=rw + query_only 변경만으로 해결되지 않음

SQLite 공식 포럼에서 동일한 Windows WAL/SHM 문제가 보고됨:
https://sqlite.org/forum/info/ba7afbd0e81501118563617430fe06d0aca052e55ece2b0d457f8e16fcf85bba
프로세스 종료 직후 -shm 파일 매핑 해제 시점과 파일 잠금 해제 시점 차이 때문에
SQLite 3.50 이후 일부 버전에서 1546이 발생할 수 있음. 개발자는 upstream 수정 커밋을 공개함.
https://sqlite.org/src/info/7c103a0b7d
현재 사용자 환경에서 정확한 원인은 Python에 포함된 SQLite 버전 및 실제 Windows 테스트로 확인해야 함.

## 적용
STEP16.3.6의 프로젝트 루트에 ZIP 내용을 덮어쓰기.
- app/database/connection.py: 공통 연결 초기화 보완
- tests/test_db_connection_recovery.py: 신규 7개 회귀 테스트
- tests/test_cli_recovery.py: 이전 Windows WAL 테스트 수정본 그대로 포함 (누적 적용 가능)

운영 DB 및 DB 스키마, AttendanceService, Repository 변경 없음.
실제 DB 최초 연결에만 Windows 1546 오류인 경우 재시도.
Python sqlite3 연결/초기 PRAGMA/실제 header 조회를 포함하며, 실패한 연결은 닫은 후 재연결.
8회 시도(최초 1 + 추가 7), 추가 대기 시간 총 3초(실제 실행 시간은 SQLite 잠금 대기 등 영향).
다른 SQLite 오류 또는 타 플랫폼 오류는 그대로 발생.
읽기 전용 연결의 mode=ro, query_only 유지. 쓰기 연결 synchronous=FULL 유지.
DB 파일 신규 생성, WAL/SHM 직접 삭제, journal_mode 변경, 트랜잭션 재실행/COMMIT 재시도, 오류 무시 없음.
기존 복구 저널 IN_FLIGHT/관리자 확인 차단 로직 유지.

## Windows 테스트
Python 및 내장 SQLite 버전 확인:
```powershell
python -c "import sys, sqlite3; print(sys.version); print(sqlite3.sqlite_version)"
```
Python의 sqlite3 모듈과 독립 sqlite3.exe의 버전은 다를 수 있음.
upstream 수정이 포함된 Python 배포판(내장 SQLite 3.54 이상 확인)을 사용하는 방향도 권장.
SQLite DLL을 임의로 교체하지 말 것.

```powershell
python -m unittest discover -s tests -p "test_db_connection_recovery.py" -v
python -m unittest discover -s tests -p "test_cli_recovery.py" -v
python -m unittest discover -s tests -v
```

Linux 환경에서는 exact extended code 모의 주입으로 재시도 코드 검증.
실제 Windows 파일 핸들 해제 race를 직접 재현하지 않았음.
Windows에서 계속 실패하는 경우 Python/SQLite 버전과 오류 로그를 확인해야 함.
운영 DB에서 강제 종료 실험 금지. 운영 프로그램의 WAL, SHM, 잠금 파일 직접 삭제 금지.
기존 CLI EXE의 경우 수정된 소스가 반영되려면 STEP16.2 빌드 절차를 통해 다시 빌드해야 함.

## Git commit
```text
fix(db): retry transient Windows SQLite WAL truncate errors on connection
```
