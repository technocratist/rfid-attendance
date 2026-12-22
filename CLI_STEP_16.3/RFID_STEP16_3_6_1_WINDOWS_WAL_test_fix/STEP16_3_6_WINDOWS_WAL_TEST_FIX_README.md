# STEP 16.3.6 — Windows 강제 종료 테스트 WAL 조회 수정

적용 대상: RFID_STEP16_3_6_gui_recovery.zip 적용 이후.

## 증상
세 테스트에서 프로세스 강제 종료 이후 테스트용 DB를 읽을 때 sqlite3.OperationalError: disk I/O error 발생.
- test_killed_after_commit_before_log_preserves_checkin
- test_killed_before_checkout_commit_preserves_open
- test_launcher_rejects_second_and_recovers_after_kill

기존 테스트 조회 함수는 파일 수준 읽기 전용 SQLite 연결(mode=ro)을 사용.
Windows에서 강제 종료 후 SQLite WAL/SHM 복구가 필요한 경우 mode=ro 조회는 실패할 가능성이 있음.
해당 Windows 환경의 오류를 직접 재현하지는 못했으며, 실제 I/O 원인은 확장 오류 코드로 확인해야 함.

## 변경
tests/test_cli_recovery.py 한 파일만 교체.
- 임시 테스트 DB 조회: mode=rw + PRAGMA query_only=ON.
- SQL 데이터/스키마 변경 차단 테스트 추가.
- 장애 발생 시 sqlite_errorcode 및 sqlite_errorname을 오류에 추가.
- 기존 강제 종료 타이밍, COMMIT/ROLLBACK 검증, 기대값, 무결성 검사, 재실행 차단 로직 그대로 유지.
- 오류 무시, 재시도, WAL/SHM 직접 삭제 없음.

운영 DB, 스키마, 출퇴근 Service, Repository 및 실제 CLI/GUI 연결/진단 로직은 변경하지 않음.
따라서 운영 환경의 강제 종료 후 진단 명령도 별도로 검증해야 함.

## 확인 방법 (Windows PowerShell)
프로젝트 루트에 ZIP 압축 해제 후 다음 명령 실행.
```powershell
python -m unittest discover -s tests -p "test_cli_recovery.py" -v
python -m unittest discover -s tests -v
```
동일한 disk I/O error가 계속되면, 새로 출력되는 SQLite error code와 SQLite error name을 확인.
운영 DB나 WAL/SHM 파일을 직접 삭제하지 말 것.

## 커밋
```text
fix(test): allow SQLite WAL recovery during Windows crash tests
```




python -m unittest discover -s tests -p "test_cli_recovery.py" -v 시, 

ERROR: test_killed_after_checkout_commit_preserves_completion (test_cli_recovery.RecoveryTests.test_killed_after_checkout_commit_preserves_completion)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 261, in test_killed_after_checkout_commit_preserves_completion
    rid,status,_,_,end,rev = self.records()[0]
                             ~~~~~~~~~~~~^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 168, in records
    return self.query("SELECT record_id,status,work_date,check_in_at,check_out_at,revision FROM attendance_records ORDER BY rowid")
           ~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 148, in query
    with closing(get_connection(self.db, read_only=False)) as conn:
                 ~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\app\database\connection.py", line 53, in get_connection
    conn.execute("PRAGMA synchronous = FULL")
    ~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
sqlite3.OperationalError: disk I/O error
SQLite error code: 1546; SQLite error name: SQLITE_IOERR_TRUNCATE

======================================================================
ERROR: test_killed_after_commit_before_log_preserves_checkin (test_cli_recovery.RecoveryTests.test_killed_after_commit_before_log_preserves_checkin)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 247, in test_killed_after_commit_before_log_preserves_checkin
    self.assertEqual(self.outcomes(),["CHECK_IN"])
                     ~~~~~~~~~~~~~^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 165, in outcomes
    return [r[0] for r in self.query("SELECT outcome FROM attendance_events ORDER BY rowid")]
                          ~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 148, in query
    with closing(get_connection(self.db, read_only=False)) as conn:
                 ~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\app\database\connection.py", line 53, in get_connection
    conn.execute("PRAGMA synchronous = FULL")
    ~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
sqlite3.OperationalError: disk I/O error
SQLite error code: 1546; SQLite error name: SQLITE_IOERR_TRUNCATE

======================================================================
ERROR: test_killed_after_mutation_before_checkin_commit (test_cli_recovery.RecoveryTests.test_killed_after_mutation_before_checkin_commit)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 227, in test_killed_after_mutation_before_checkin_commit
    self.assertEqual(self.outcomes(),[])
                     ~~~~~~~~~~~~~^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 165, in outcomes
    return [r[0] for r in self.query("SELECT outcome FROM attendance_events ORDER BY rowid")]
                          ~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 148, in query
    with closing(get_connection(self.db, read_only=False)) as conn:
                 ~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\app\database\connection.py", line 53, in get_connection
    conn.execute("PRAGMA synchronous = FULL")
    ~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
sqlite3.OperationalError: disk I/O error
SQLite error code: 1546; SQLite error name: SQLITE_IOERR_TRUNCATE

======================================================================
ERROR: test_killed_before_checkout_commit_preserves_open (test_cli_recovery.RecoveryTests.test_killed_before_checkout_commit_preserves_open)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 238, in test_killed_before_checkout_commit_preserves_open
    self.assertEqual(self.outcomes(),["CHECK_IN"])
                     ~~~~~~~~~~~~~^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 165, in outcomes
    return [r[0] for r in self.query("SELECT outcome FROM attendance_events ORDER BY rowid")]
                          ~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 148, in query
    with closing(get_connection(self.db, read_only=False)) as conn:
                 ~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\app\database\connection.py", line 53, in get_connection
    conn.execute("PRAGMA synchronous = FULL")
    ~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
sqlite3.OperationalError: disk I/O error
SQLite error code: 1546; SQLite error name: SQLITE_IOERR_TRUNCATE

======================================================================
ERROR: test_launcher_rejects_second_and_recovers_after_kill (test_cli_recovery.RecoveryTests.test_launcher_rejects_second_and_recovers_after_kill)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 343, in test_launcher_rejects_second_and_recovers_after_kill
    self.assertEqual(self.outcomes(),[])
                     ~~~~~~~~~~~~~^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 165, in outcomes
    return [r[0] for r in self.query("SELECT outcome FROM attendance_events ORDER BY rowid")]
                          ~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\tests\test_cli_recovery.py", line 148, in query
    with closing(get_connection(self.db, read_only=False)) as conn:
                 ~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "E:\dev_python_projects\A. RFID_Attendance_Agent\app\database\connection.py", line 53, in get_connection
    conn.execute("PRAGMA synchronous = FULL")
    ~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
sqlite3.OperationalError: disk I/O error
SQLite error code: 1546; SQLite error name: SQLITE_IOERR_TRUNCATE

----------------------------------------------------------------------
Ran 27 tests in 19.094s

FAILED (errors=5)