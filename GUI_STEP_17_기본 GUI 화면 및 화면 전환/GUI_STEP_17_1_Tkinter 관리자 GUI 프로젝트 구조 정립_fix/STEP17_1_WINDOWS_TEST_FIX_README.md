# STEP 17.1 — Windows 회귀 테스트 수정

기준: STEP 17.1 적용 이후 Windows Python 3.13.15 에서 보고된
test_auto_worker_while_input_idle 및 test_gui_help_headless 오류.

## 변경 범위

기존 프로젝트 루트에 압축 해제해 다음 두 테스트 파일만 교체합니다.

- tests/test_backup.py
- tests/test_gui_navigation.py

운영 코드(AttendanceService, backup_service, BackupWorker, attendance_cli,
admin_gui, DB connection, 스키마, EXE, 자동 실행 등)는 변경하지 않습니다.
실제 데이터베이스, 로그, 설정 파일에는 접근하거나 수정하지 않습니다.

### 백업 테스트

기존 reader의 10초 대기는 실제 백업의 120초 처리 예산보다 짧고,
Windows에서 manifest 파일을 fsync하는 중 타임아웃이 발생할 수 있습니다.
CLI는 reader AssertionError를 입력 오류로 처리하여 exit code 1을 반환합니다.
BackupWorker.close()의 8초 join 이후에도 스레드가 살아 있는 경우,
임시 디렉터리 삭제와 충돌하여 WinError 32가 발생할 수 있습니다.
현장 파일 잠금의 정확한 원인이 디스크/보안 프로그램/기타 I/O인지 여부는
제공된 오류 로그만으로 확정할 수 없습니다.

수정 테스트는 실제 CLI, SQLite, BackupWorker를 격리된 자식 프로세스에서
실행합니다. on_status의 성공/실패 통보에 따라 백업 완료를 확인합니다.
reader의 대기 상한은 기존 BACKUP_TIMEOUT + 5초(125초),
자식 프로세스의 제한시간은 BACKUP_TIMEOUT + 30초(150초)입니다.
정상 완료 후에는 즉시 반환합니다. 제한시간 초과 시 자식 프로세스를
종료하고 회수한 후에 부모의 임시 디렉터리 정리가 진행됩니다.
실제 백업 실패/스레드 미종료/비정상 exit code는 그대로 실패 판정합니다.
완료된 스냅샷 1건의 무결성 및 로컬/스냅샷에 출퇴근 이벤트가
발생하지 않은 것도 검사합니다. 운영 백업 제한시간/간격은 변경하지 않습니다.

### GUI 도움말 테스트

기존 테스트는 subprocess의 한글 도움말 출력을 무조건 UTF-8로
디코딩합니다. Windows CP949 출력에서는 디코딩 실패가 발생할 수 있고,
Windows subprocess reader thread가 실패하면 stdout이 None으로
남아 후속 assertIn에서 TypeError가 발생할 수 있습니다.

수정 테스트는 UTF-8과 CP949 환경을 각각 지정하여 raw bytes로 캡처하고,
종료 코드, employees 경로 및 인코딩된 한글 도움말을 검증합니다.
GUI 실행 옵션이나 출력 인코딩 등 운영 코드는 변경하지 않습니다.

## 재검증 명령어 (PowerShell)

    python -m unittest discover -s tests -p "test_gui_navigation.py" -v
    python -m unittest discover -s tests -p "test_backup.py" -v
    python -m unittest discover -s tests -v

백업 테스트 33건, GUI navigation 테스트 10건 모두 통과해야 합니다.
실제 실패가 발생하면 출력에 표시되는 CLI exit, backup states, reader calls,
worker alive 및 traceback을 공유해 주세요. Windows 실제 검증은 남아 있습니다.

## Linux 재현 및 검증 결과

- 기존 GUI 테스트: CP949 강제 출력 시 UnicodeDecodeError 재현.
- 수정 GUI 테스트: UTF-8과 CP949 모두 정상 통과.
- 기존 백업 테스트: manifest 실제 fsync에 11초 지연을 넣어 exit code 1 재현.
- 수정 백업 테스트: 동일한 11초 지연에도 정상 통과.
- 해당 테스트 모듈 전체: 43건 통과, 실패/오류 0건.
- 전체 회귀: 497건 중 461건 통과, 34건 skip, 1건 실패, 1건 오류.
  남은 두 건은 기존 rich 패키지가 Linux 실행 환경에 미설치된 문제이며
  STEP 17.1 이전 기준에서도 재현됐습니다. Linux에서는 실제 Windows
  파일 잠금이나 Tk 창 테스트를 완전히 검증할 수 없으므로 Windows에서
  전체 suite를 다시 실행하여 확정합니다.

이 변경은 테스트 환경의 시간/인코딩/종료 순서를 보다 신뢰성 있게 만드는
것이지 백업 실패를 무시하거나 테스트를 비활성화하는 것이 아닙니다.
