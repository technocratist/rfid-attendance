# STEP 14 — SQLite DB 자동 백업 및 복구 (STEP 18 호환)

## 설치
이 ZIP은 STEP 18까지 통합된 프로젝트에 덮어쓰는 추가/변경 파일 모음이다.
기존 SQLite 스키마, RFID 처리 로직, 관리자 GUI 및 관리자 인증 코드는 변경하지
않는다. STEP 15 자동 실행 모듈에는 선택적인 백업 설정만 추가한다.
Python 3.12+, SQLite 3.38+, 표준 라이브러리만 사용한다. DB 파일, 개인정보,
실제 백업 및 운영 로그는 포함하지 않는다. 후속 STEP 15 ZIP으로 자동 실행 스크립트를
덮어쓰면 백업 옵션이 사라질 수 있으므로 STEP 18 통합 뒤 이 ZIP을 적용하는 것을 권장한다.

## 1. 운영 정책

| 항목 | 기본값 |
|---|---|
| 시작 시 | 유효한 지점/단말 CLI 초기화 후 백업 확인 |
| 주기 | 최근 검증된 백업 생성 후 60분 (CLI 실행 중) |
| 보관 | 최근 168개 (연속 정상 운영 시 약 7일) |
| 실패 후 재시도 | 5분 후, 짧은 설정 주기는 해당 주기 |
| 저장 위치 | 실제 DB의 부모 폴더/backups/DB 경로 식별값 |
| 백업 | SQLite Online Backup API (sqlite3.Connection.backup) |
| 검증 | 스키마 v1, 필수 객체 존재, integrity_check, foreign_key_check, SHA-256 |
| 저장 완료 | 임시 폴더에서 검증 및 파일 fsync 후 동일 파일시스템 내 이름 변경 |
| 공간 | 예상 DB 크기 + 256 MiB의 여유 공간 확인, 복사 중에도 점검 |
| 복구 | 기존 파일을 덮어쓰지 않고 새로운 .db 파일 생성, WAL 모드 적용 |
| 자동 백업 로그 | 기존 attendance.log / error.log |

CLI가 RFID 입력을 기다리는 동안에도 별도 스레드, 별도 DB 연결로 동작한다.
GUI는 열 필요가 없다. PC가 종료/절전되거나 CLI가 종료된 동안 백업하지 않는다.
종료 시 중단 신호를 보내고 최대 8초 기다린다. 짧게 실행 후 종료할 때는
첫 백업이 완료되지 않을 수 있다. 필요한 경우 수동 백업을 별도로 실행한다.

재시작 시 최근 60분 이내의 백업이 있으면 다시 검증하여 중복 생성을 피한다.
백업 오류만으로 출퇴근 기록을 중단하지 않는다. SQLite 경합, 저장매체 고장은
업무 기록에도 영향을 줄 수 있으므로 운영 로그 확인이 필요하다.
백업 생성 시간은 UTC 완료 시간이며 데이터의 마지막 트랜잭션 시간과 정확히
같다는 의미는 아니다. 시스템 시간 오류, 백업 실패, PC 종료가 발생하면
1시간 복구 시점 목표(RPO)는 보장되지 않는다.

168개는 날짜가 아닌 개수 제한이다. 수동 백업도 같은 보관 정책을 적용한다.
새 백업 성공 후에만 초과 사본 중 검증된 오래된 사본을 삭제한다.
손상된 사본과 알 수 없는 파일, 잠금 마커 및 강제 종료로 남은 .incomplete-*
폴더는 자동 삭제하지 않는다. 이상 사본이나 삭제 오류로 보관 개수를 초과할 수 있다.

## 2. 자동 백업 실행

기존 CLI 명령은 그대로 실행하면 자동 백업이 활성화된다. 테스트 DB 예시:

    python attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --no-sound

실제 DB와 지점/단말 코드에 맞게 수정한다. 예시는 MANUAL_TEST 모드이며
실제 RFID 운영인 경우에만 --hid를 추가한다.

선택 설정 (E: 드라이브는 실제 준비된 별도 로컬 드라이브로 변경):

    python attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --backup-dir "E:\RFID_Backups" --backup-interval-minutes 60 --backup-keep 168 --no-sound

- --backup-dir: 백업 상위 폴더 (쓰기 가능한 로컬 경로)
- --backup-interval-minutes: 1~10080분, 기본 60
- --backup-keep: 1~10000개, 기본 168
- --no-auto-backup: 자동 백업 끄기 (일시 검증용, 운영에서는 권장하지 않음)

운영 DB와 테스트 DB는 실제 DB 경로에 따라 분리한다.
경로를 이동하거나 바꾸면 다른 백업 네임스페이스가 생성된다.
자동 백업 스레드는 별도 콘솔/GUI 및 비프음을 사용하지 않는다.

## 3. 수동 백업, 조회, 검증

프로젝트 루트에서 PowerShell/VS Code 터미널을 사용한다.
실제 운영 DB 대신 먼저 테스트 DB에서 검증한다.
CLI 실행 중에도 수동 백업이 가능하나 RFID HID 입력 포커스를 빼앗지 않도록
운영 시간 외에 다른 콘솔을 사용하는 것이 안전하다.

    python -m scripts.db_backup create --db data/attendance_hardware_test.db
    python -m scripts.db_backup list --db data/attendance_hardware_test.db

자동 백업과 같은 디렉터리/보관 개수를 지정할 때:

    python -m scripts.db_backup create --db data/attendance_hardware_test.db --backup-dir "E:\RFID_Backups" --keep 168
    python -m scripts.db_backup list --db data/attendance_hardware_test.db --backup-dir "E:\RFID_Backups"

목록에 나타난 실제 snapshot 폴더 전체 경로를 복사해서 다음 값을 교체한다.
목록 자체는 메타데이터 및 크기 검사일 뿐 전체 검증을 뜻하지 않는다.

    $snapshot = "C:\실제경로\backups\DB식별값\snapshot-실제폴더명"
    python -m scripts.db_backup verify --snapshot "$snapshot"

VERIFY_OK이면 SHA-256, 필수 스키마 객체, integrity_check,
foreign_key_check에 통과한 것이다. SQL 정의나 업무 정합성 전체를 증명하는
것은 아니다.

## 4. 저장 구조

    data/
    ├── attendance.db
    ├── attendance.db-wal
    ├── attendance.db-shm
    └── backups/
        └── <DB 경로 SHA-256 앞 32자리>/
            ├── .backup.lock
            ├── snapshot-<UTC 시각>-<UUID>/
            │   ├── snapshot.db
            │   └── manifest.json
            └── snapshot-<UTC 시각>-<UUID>/
                ├── snapshot.db
                └── manifest.json

운영 DB는 WAL 방식이고 백업은 자체 완결형 DELETE 모드 SQLite 파일이므로
백업에 별도의 -wal/-shm 파일을 복사할 필요가 없다. .incomplete-* 폴더는
복구 대상으로 취급하지 않는다. snapshot.db와 manifest.json을 함께 보관하고
폴더 이름을 변경하거나 다른 파일을 추가하지 않는다. 장기 보존용 사본은
관리되는 저장소 밖에 원래 snapshot 폴더 이름 그대로 복사한다.
검증/복구 중 보관 정책으로 선택 사본이 삭제되면 명령은 실패할 수 있다.

manifest: format=1, source_key, created_at_utc, schema_version=1,
size_bytes, sha256. SHA-256은 우발적 손상 검출이며 악의적 변조를 방지하는
서명이나 암호화가 아니다. 신뢰된 로컬 폴더를 사용한다.

## 5. 장애 복구 절차 (수동 승인, 비파괴)

운영 DB 직접 덮어쓰기 및 자동 전환은 제공하지 않는다.

1. STEP 15 예약 작업을 Disable하고 CLI에서 Ctrl+C로 정상 종료한다.
   GUI 등 다른 DB 사용 프로세스도 모두 종료한다. 마지막 처리 결과가
   불명확하다면 STEP 16 방식대로 로그 및 원본 .db/-wal/-shm을 보존한다.
   원본 파일을 임의 삭제하지 않는다.
2. 가장 최근 정상 백업 또는 장애 직전의 정상 백업을 선택한다. 원본
   DB 파일이 없더라도 원래 경로를 --db에 주면 목록을 조회할 수 있다.
3. verify를 실행한다. 검증 실패 시 다른 백업을 선택한다.
4. 존재하지 않는 새로운 DB 경로를 지정한다.

       python -m scripts.db_backup restore --snapshot "$snapshot" --target data/attendance_recovered.db --confirm

   임시 DB에 백업을 복사하고 다시 SHA-256/SQLite 검증, WAL 설정 후
   원자적 no-clobber hard link로 새 파일을 게시한다. Windows NTFS/Linux
   등 hard link 지원 로컬 파일시스템이 필요하다. 지원하지 않으면 실패한다.
   기존 DB나 대상 -wal/-shm/-journal이 존재할 경우 실패하며 원본을 건드리지 않는다.
5. STEP 16의 읽기 전용 진단:

       python -m scripts.recovery_status --db data/attendance_recovered.db --branch-code TEST-BR-001 --device-code TEST-DEV-001

   지점, 단말, 마지막 이벤트, 진행 중 근무 세션, 시간 차단 상태를 검토한다.
   원본/근태 증빙/로그와 대조해 백업 이후 누락된 출퇴근 및 급여 확정 자료를
   확인한다. 관리자 비밀번호 해시/잠금, 감사 로그 및 sync_outbox도
   백업 시점으로 돌아간다. 이후 중앙 서버 연계 시 중복 전송과 충돌도 확인한다.
6. 검토 후 CLI 및 GUI의 --db를 새 DB로 변경한다. 자동 실행 작업도 STEP 15
   방식으로 기존 작업을 중단/삭제한 뒤 새 DB 설정으로 다시 등록한다.
   원본은 별도 보존하고 두 DB에 동시에 기록하지 않는다.
   누락 기록 확인 전 자동 재태그, 급여 확정 및 송금을 하지 않는다.

## 6. Windows 자동 실행

기존 STEP 15 예약 작업은 변경 없이 CLI 다음 시작부터 기본 자동 백업 정책을
사용한다. 별도 백업용 예약 작업은 필요 없다. 저장 위치/주기/보관 개수를
변경할 경우 기존 작업 Disable, 정상 종료, Remove (-ConfirmReady) 후 재등록한다.
백업 경로는 Windows에서 미리 만들고 쓰기 권한을 확인한다.

    .\windows\manage_autostart.ps1 -Action Register -DbPath "data\attendance_hardware_test.db" -BranchCode TEST-BR-001 -DeviceCode TEST-DEV-001 -Mode TEST -BackupDir "E:\RFID_Backups" -BackupIntervalMinutes 60 -BackupKeep 168

기존 PythonPath/NoSound 옵션도 계속 사용할 수 있다.
--check는 DB 읽기 검증만 실시하고 백업 폴더/파일을 만들지 않는다.
작업 상태가 Running인지뿐 아니라 BACKUP_OK와 검증 가능한 백업을 확인한다.
PC 종료/로그인 이전 백업 또는 독립 백업 스케줄러는 구현하지 않는다.

## 7. 로그 및 반환 코드

자동 백업은 STEP 12 운영 로그 사용:
- BACKUP_OK: 백업 ID, 바이트, 삭제 개수
- BACKUP_RECENT: 유효한 최근 백업 확인, 생략
- BACKUP_FAILED / BACKUP_TIMEOUT / BACKUP_BUSY
- BACKUP_RETENTION_WARNING: 보관 정책 미완료 / 이상 사본
- BACKUP_START_FAILED / BACKUP_SHUTDOWN_PENDING / BACKUP_DISABLED

수동 명령은 콘솔에 BACKUP_OK / VERIFY_OK / RESTORE_OK / BACKUP_ERROR 출력.
정상 0, 오류 1, 목록/보관 경고 2, Ctrl+C 130. 잘못된 명령 인자는 2.
백업/복구는 운영 DB의 비즈니스 데이터를 수정하지 않으므로 운영 DB의
append-only 감사 테이블을 변경하지 않는다. 복구 승인, 선택 백업 ID 및
복구 날짜는 운영자가 별도 장애/감사 기록에 남긴다. 복구된 감사 로그는
백업 이후 변경을 포함하지 않는다.

## 8. 보안 및 용량

백업에는 실제 직원 개인정보, 근태, 급여 및 관리자 비밀번호 해시가 포함된다.
기본 백업 파일은 암호화하지 않는다. 동일 디스크 백업은 물리적 장애,
랜섬웨어, 도난 또는 OS 수준 변조를 방지하지 못한다. 권한 제한된 별도 저장소
또는 암호화된 외장 디스크에 추가 보관한다. 원본 운영 DB를 네트워크
파일시스템/동기화 폴더에 두지 않는다. 검증 및 복구 훈련을 주기적으로 실행한다.

스냅샷 평균 10 MiB라면 168개는 약 1.64 GiB (임시 파일/메타데이터 별도).
초기 및 복사 중 256 MiB 여유 확인은 다른 프로세스의 디스크 사용까지
보장하지 않는다. 이상 사본/.incomplete-*는 운영자가 별도 검토한다.
정상 백업 확인 전에 공간 확보 목적으로 기존 백업을 일괄 삭제하지 않는다.
소스/백업/잠금 디렉터리를 OS ACL로 보호한다. Windows에서는 Python 파일
mode로 ACL을 직접 설정하지 않는다.
파일 fsync 및 동일 파일시스템 내 원자적 게시를 사용하지만 Python 표준
라이브러리로 Windows 디렉터리 fsync를 보장하지 않는다. 정전 뒤에는 재검증한다.

Git에 운영 DB/백업/로그가 포함되지 않도록 기존 .gitignore를 확인한다.
이 ZIP에서 기존 .gitignore는 덮어쓰지 않는다. 필요시 추가:

    data/
    backups/
    logs/
    .runtime/
    *.db
    *.db-wal
    *.db-shm
    *.db-journal
    .incomplete-*/
    .restore-*

## 9. 개발 구조 및 테스트

    attendance_cli.py                       # 변경: worker lifecycle 및 설정
    app/services/backup_service.py          # 신규: 온라인 백업, 검증, 보관, 복구
    app/infrastructure/backup_worker.py     # 신규: 스레드, 주기, 오류/재시도
    scripts/db_backup.py                    # 신규: create/list/verify/restore
    scripts/windows_autostart.py            # 변경: 백업 옵션 전달
    windows/manage_autostart.ps1            # 변경: 예약 작업 백업 옵션
    tests/test_backup.py                    # 신규: SQLite, 실패, CLI, 복구 테스트
    tests/test_windows_autostart.py         # 변경: 백업 옵션 전달 검증
    STEP14_README.md
    STEP14_TEST_RESULTS.txt

실행:

    python -m unittest discover -s tests -p test_backup.py -v
    python -m unittest discover -s tests -v

모든 테스트는 임시 DB에서 실행한다. 실제 Windows 장비, PowerShell 작업 등록,
NTFS hard link, USB RFID 태그, 실제 장시간 운영 및 정전 복구는 실기 검증이
필요하다. 이번 단계는 관리자 GUI에 버튼을 추가하지 않고 독립 CLI 관리 기능으로
제공한다.
