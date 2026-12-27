# STEP 17.7 — DB 연결 및 시스템 상태 표시

## 적용 방법

STEP 17.6까지 적용한 프로젝트 루트에 ZIP 내용물을 병합합니다.
신규 및 변경 파일만 포함하며 운영 DB, 설정 파일, EXE, 가상환경은 포함하지 않습니다.
기존 RFID CLI/직원용 GUI, 출퇴근 Service/Repository, DB 스키마, SQLite 연결/WAL 설정,
백업 생성·보존·복구 및 관리자 인증 정책은 변경하지 않습니다.
신규 패키지 설치나 DB 마이그레이션도 필요하지 않습니다.

## 실행

프로젝트 루트 PowerShell에서 (가상환경 활성화 후):

    python admin_gui.py --preview-system

로그인 또는 실제 DB/백업 접근 없이 시스템 상태 화면을 확인합니다.
화면의 DB/백업 값은 가상 데이터입니다. KST 시계는 실제 로컬 시각입니다.

운영 환경에서는 기존 설정 파일을 이용합니다.

    python admin_gui.py --config .\cli_config.json

로그인 후 좌측 "시스템 관리" 메뉴로 이동합니다.
최초 화면을 시스템 관리로 지정하려면:

    python admin_gui.py --config .\cli_config.json --page system

직접 경로 지정도 기존과 동일합니다.

    python admin_gui.py --db .\data\attendance.db --branch-code TEST-BR-001

실제 지점 코드와 경로를 사용하세요. --config와 --db/--branch-code는 함께 쓰지 않습니다.
--config 사용 시 cli_config.json의 기존 backup_dir(설정하지 않으면 DB 부모/backups)을 사용합니다.
--db 사용 시 기존 기본 백업 경로(DB 부모/backups)를 사용합니다.

## 화면 기능

* 하단 상태 표시줄: 최근 점검 시각(HH:MM), DB 연결 여부, 스키마 버전, 백업 상태,
  초 단위 KST 로컬 시스템 시각. 녹색 정상 / 황색 주의 / 적색 오류.
* 시스템 관리: SQLite 연결 결과, 스키마 실제/지원 버전, 백업 상태,
  최근 완료 백업의 KST 시각, 최근 점검 시각, 점검 오류 사유.
* 실제 DB의 PRAGMA user_version과 sqlite_schema를 읽기 전용 연결로 조회하며,
  버전 불일치는 연결 성공과 구분합니다. DB 전체 무결성을 보증하지 않습니다.
* 백업은 기존 STEP14 list_snapshots를 재사용하여 현재 DB의 source_key에 대응하는
  완료 파일/manifest를 읽습니다. 미완성 폴더는 무시하며, 다른 DB 백업은 포함하지 않습니다.
* AVAILABLE: 완료 파일의 메타데이터 확인. NONE: 완료 백업 없음.
  WARNING: 의심스러운 관리 대상 항목 발견(정상 메타데이터를 가진 최근 완료 백업은 별도 표시).
  ERROR: 백업 목록 조회 실패. DB 조회가 실패해도 독립적으로 백업을 점검합니다.
* 메타데이터 검사는 백업 파일 내용의 해시·DB 무결성 확인을 대체하지 않습니다.
  현존하는 완료 파일의 생성 시각을 표시하며 마지막 백업 시도의 성공 여부,
  백업 프로세스 실행 여부 또는 이후 백업 실패를 단정하지 않습니다.
  기존 백업 오류 로그에는 현재 DB를 식별하는 정보가 없으므로
  다른 DB의 로그를 잘못 표시하지 않도록 마지막 시도 결과를 추정하지 않습니다.
  최근 시도 오류는 해당 단말기 운영 로그(attendance.log / error.log)의
  BACKUP_FAILED, BACKUP_TIMEOUT, BACKUP_BUSY 등을 확인합니다.
  상세 로그 조회·수동 백업·복구·무결성 검사는 STEP 26에서 구현합니다.
* DB/백업 점검은 로그인 성공 후, 시스템 페이지 진입 시, 새로고침 버튼 클릭 시만 수행합니다.
  상태 표시줄은 마지막 점검 결과이며 실시간 연결 보증이 아닙니다.
  읽기 오류가 발생하면 이전 성공 값을 유지하지 않고 오류/확인 불가를 표시합니다.
  1초마다 갱신되는 시계는 별도의 Tk after 콜백이며 DB/백업을 다시 읽지 않습니다.
  로그아웃/창 종료 시 타이머를 취소합니다.
* KST는 기존 system_clock의 시간대 정책을 재사용합니다. 외부 시각 동기화 또는
  정확도 보증은 하지 않습니다.
* 점검은 기존 SQLite 연결 정책의 짧은 동기식 읽기를 사용합니다.
  잠금, 파일 시스템, WAL 초기 연결 재시도 등으로 지연될 수 있습니다.
  자동 백업 프로세스나 DB 쓰기 작업을 새로 시작하지 않습니다.
* 기존 인증 후에만 실제 시스템 화면에 접근합니다. 점검은 직원/계정 데이터를
  조회하지 않고 운영 메타데이터만 반환합니다. 로그인 전 DB 오류는 기존 인증 오류 정책을 따릅니다.

## 파일 구조

    app/
        gui/
            application.py
            bootstrap.py
            context.py
            layout_preview.py
            system_status_view.py
            components/status_bar.py
            pages/system.py
        services/system_status_service.py
    tests/test_admin_system_status.py
    STEP17_7_README.md
    STEP17_7_TEST_RESULTS.txt

## STEP 17.7 단일 테스트

    python -m unittest discover -s tests -p "test_admin_system_status.py" -v

실제 임시 DB/백업, 버전 불일치·파일 누락·손상, 백업 분리·미완성·manifest 오류,
읽기 전용 및 오류 안전 표시, KST, 미리보기 및 타이머 계약을 확인합니다.
Windows 실제 창에서는 로그인/메뉴/새로고침/오류 상태 및 타이머 해제 테스트도 실행됩니다.
작성 환경에서는 25개 중 23개 통과, 2개 그래픽 디스플레이 부재로 skip, 실패 0개.
전체 회귀 테스트는 이번 단계에서 실행하지 않았습니다.

## 수동 확인

1. --preview-system: 샘플 표시, 최근 백업 시각, 하단 시계의 초 갱신 확인.
2. --config: 정상 로그인 후 시스템 메뉴의 DB 연결 정상, v1 확인.
3. 실제 정상 완료 백업이 있다면 그 시각이 KST로 나오는지 확인.
   백업이 아직 없어도 출퇴근 처리에는 영향을 주지 않아야 합니다.
4. 새로고침 후 최근 점검 시각이 갱신되는지 확인.
5. 로그인 후 창을 닫고 다시 실행하거나 로그아웃하여 정상 복귀 확인.
6. 오류 테스트는 단일 테스트의 임시 DB를 사용하세요. 운영 DB의 이름을 바꾸거나
   WAL/SHM 파일을 삭제하거나 실제 백업을 손상시킬 필요가 없습니다.

추천 커밋 메시지:

    feat(admin-gui): add database and backup status monitoring
