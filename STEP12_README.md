# STEP 12 — 오류 및 시스템 로그

## 설치
STEP 01~11이 적용된 프로젝트 루트에 ZIP을 풀고 동일 경로 파일을 덮어쓴다.
Python 3.12+, SQLite schema_v1.sql, 외부 패키지는 필요 없다.
운영 DB 또는 스키마를 변경/초기화하지 않는다.

## 실행 (STEP 10 테스트 DB)
    python attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --hid

기존 실행 옵션을 그대로 사용한다. 로그 경로를 바꾸려면 다음 옵션 추가:
    --log-dir logs/hardware_test

기본 경로는 프로젝트 루트의 logs/이다. 폴더와 두 로그 파일은 시작 시 생성한다.
- attendance.log: INFO, WARNING, ERROR, CRITICAL
- error.log: ERROR, CRITICAL (attendance.log에도 같은 내용)
- UTF-8, KST(+09:00) 밀리초 표기, PID 포함.
- 파일마다 5 MiB, 백업 3개(.1~.3), 두 로그 합계 약 40 MiB. 단일 행 길이 및 파일 시스템에 따라 약간 달라질 수 있다.
- 파일 로테이션은 용량 기반이다. 날짜별 삭제나 장기 보존 정책은 아니다.
- 단일 CLI 인스턴스 전제. 여러 프로세스가 동일 로그 파일을 동시에 회전시키는 구조는 지원하지 않는다.

## 정책
- 정상/중복 태그는 INFO, 유효하지 않은 태그/시간 검토/미등록/비활성은 WARNING.
- 정상 DB COMMIT이 확인된 뒤에만 TAG_COMMITTED를 기록한다. 이 이름은 태그 이벤트 저장 완료를 뜻하며 REVIEW 등도 포함한다.
- DB/입력/설정 오류는 오류 코드 및 발생 단계, SQLite 숫자 코드, 함수·라인, 예외 종류로 기록한다.
- UID, 직원 이름/ID, 근무 기록 ID, 입력 문자열, 예외 전문, SQL 파라미터, 경로를 로그에 남기지 않는다.
  단, DB 이벤트 UUID는 추적용으로 남으며 DB와 대조하면 개인 근무 정보에 연결될 수 있다. logs/ 접근 권한을 제한한다.
- 기존 CLI 화면에는 직원 이름이 표시된다. DB의 원본 RFID 이벤트도 그대로 보존한다.
- 처리 실패 시 출퇴근을 자동 재시도하지 않는다. commit=UNKNOWN은 성공 여부를 확인할 수 없다는 뜻이며 DB를 대조해야 한다.
- DB COMMIT 뒤 내부 메모리 상태 또는 화면 출력에 실패하면 commit=YES를 기록하고 안전하게 종료한다.
- 비프음 재생 불가 시 세션은 유지하며 경고는 실행당 1회. 예기치 않은 비프음 예외는 ERROR에도 기록한다.
- 로그 파일을 열 수 없는 시작 오류는 DB 접근 전에 종료한다.
- 실행 중 로그 쓰기/회전 실패는 stderr 경고(핸들러당 1회)로 알리고 근무 데이터 저장을 우선한다.
  이 경우 일부 로그가 유실될 수 있으며, SQLite DB가 출퇴근 원본이다.
- Ctrl+C가 입력 대기 중 발생하면 기존 입력 모듈 정책과 동일하게 정상 종료(EOF/INPUT_END).
  처리 중 인터럽트는 APP_INTERRUPTED 및 상태 확인 안내, exit 130.
- 로그의 시각은 로컬 OS 시각을 KST로 표현하며, STEP 11 SUSPECT 발생 시 실제 시각을 보증하지 않는다.
- STEP 11 복구 스크립트는 기존 audit_logs를 사용한다(별도 CLI 유틸리티는 이번 파일 로깅 범위에 포함하지 않음).
- 운영 로그는 보안 감사 로그가 아니며 변경 방지/원격 전송/자동 재시작은 미구현.

## 확인 (PowerShell)
    Get-Content .\logs\attendance.log -Tail 30
    Get-Content .\logs\error.log -Tail 30 -Wait

## 테스트
    python -m unittest discover -s tests -p test_logging.py -v
    python -m unittest discover -s tests -v

기존 67 + 신규 19 = 86개 자동 테스트 통과(Python 3.12, Linux).
별도 파일 DB와 실제 CLI 프로세스에 모의 키보드 입력을 전달하여
7개 이벤트, 2개 COMPLETED 세션, DB 무결성, 로그 파일 분리 및 DB_NOT_FOUND 오류를 검증.
실제 Windows RFID/비프음 물리 검증은 별도.

Git에 운영 DB, 로그를 커밋하지 않는다. 예: .gitignore에 logs/ 및 DB 관련 패턴 확인.
