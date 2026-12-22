# STEP 16.3.5 — 직원용 GUI 로그 및 시스템 운영 기능 연동

## 1. 적용
STEP16.3.4 최종 Windows NumLock 수정판까지 적용된 프로젝트에 이 ZIP을 덮어씁니다.
기존 CLI/EXE/직원용 GUI를 먼저 종료하고 자동실행된 CLI가 있다면 비활성화합니다.
STEP15/16.2 공식 CLI 런처와 GUI는 동일한 실행 잠금 및 DB별 잠금을 공유합니다.
직접 attendance_cli.py 실행은 잠금을 우회하므로 함께 사용하지 마십시오.

기존 DB, Service, Repository, 기존 cli_config.json, RFID 입력 모듈(Windows NumLock 수정)
및 DB 스키마는 변경하지 않습니다. 신규 의존성 설치도 필요 없습니다.

## 2. 실행
```powershell
python attendance_gui.py --config .\cli_config.json
```
기존 config를 자동 사용하므로 python attendance_gui.py로도 실행 가능.
mode=HID는 실제 출퇴근 기록을 저장하고, mode=TEST는 검토 이벤트만 저장합니다.
처음에는 반드시 별도의 테스트 DB로 확인하십시오.

비프음 끄기:
`python attendance_gui.py --config .\cli_config.json --no-sound`
기존 config의 no_sound=true도 버튼 클릭음과 결과음을 모두 비활성화합니다.

자동 백업 끄기:
`python attendance_gui.py --config .\cli_config.json --no-auto-backup`
(테스트 용도로만 사용 권장. 기존 CLI 옵션과 동일.)

--preview와 --diagnose-hid는 기존 DB/파일 로그/자동 백업 없는 동작을 유지.

### 기존 설정 그대로 이용
| 키 | 역할 | 생략 시 기본 |
|---|---|---|
| db_path | 외부 SQLite DB | 필수 |
| branch_code, device_code, mode | 지점, 단말, HID/TEST | 필수 |
| log_dir | 시스템 파일 로그 저장 디렉터리 | logs |
| backup_dir | DB별 백업 폴더 상위 경로 | DB 부모/backups |
| backup_interval_minutes | 백업 주기 (1~10080분) | 60 |
| backup_keep | DB별 유지 스냅샷 수 (1~10000) | 168 |
| no_sound | 버튼/결과 비프음 끄기 | false |
경로는 설정 JSON의 위치를 기준으로 해석됩니다. 기존 설정을 임의 덮어쓰지 마십시오.

## 3. 화면 출력

| 결과 | 색상 및 메시지 |
|---|---|
| 출근 성공 | 녹색, 이름 + 출근 완료 |
| 퇴근 성공 | 파란색, 이름 + 퇴근 완료 |
| 중복, 버튼 미선택, 관리자 검토 | 주황/갈색 경고 |
| 미등록, 비활성, 유효하지 않은 카드 | 적색 |
| DB 장애, 저장 또는 상태 확인 실패 | 적색 + 입력 차단 |
각 로그 앞에는 KST 시각 표시. 서비스 결과는 실제 태그 수신 시각을 사용합니다.
직원 이름을 아직 알 수 없는 미등록/시간 이상 등은 이름을 강제 조회하지 않습니다.
화면에는 최대 200개 논리 로그 행(버튼 선택 및 운영 안내 포함)을 보관합니다.
화면에서 줄바꿈되어 보이는 경우 실제 로그 이벤트 1건으로 계산합니다.
최신 로그 자동 스크롤, 오래된 행부터 제거. DB 또는 파일 로그에는 영향을 주지 않음.
하단에 DB 상태, 시간 상태, 백업 상태, 파일 로그 상태를 표시합니다.

## 4. 기존 운영 모듈 재사용
- app/infrastructure/sound_player.py: 기존 CLI 결과별 비프음 패턴 재사용.
  버튼 클릭 1400Hz 55ms를 유지. 단일 비동기 오디오 채널로 클릭/결과음을 직렬화.
  클릭음은 재생 중 coalesce, 결과음 대기열 최대 8개. 과부하/오디오 실패는 경고 후
  누락될 수 있으며 DB 기록을 재처리하지 않음. 앱 종료 시 대기 음은 취소.
- 기존 AttendanceService, ClockMonitor, ClockStateRepository 이용.
  태그 시 로컬 벽시계/monotonic 점검, 지속 clock_hold, DB 시각 역행 점검.
  LOCAL 상태는 외부 NTP 검증을 의미하지 않음. 시간 이상은 SUSPECT 및 관리자 검토
  이벤트로 저장하고 실제 출퇴근 기록을 만들지 않음. 이전 hold가 있으면 시작 시 안내.
  별도 백그라운드 NTP 점검이나 hold 자동 해제 없음.
- 기존 logging_config와 error_handler 사용. KST UTF-8 순환 로그.
  attendance.log(INFO 이상), error.log(ERROR 이상). 파일당 5MiB, 이전 3개 유지.
  APP_START, APP_STOP, DB_READY, TAG_COMMITTED, TAG_SKIPPED, FAILURE,
  CLOCK_HOLD_ACTIVE, BACKUP_*, SOUND_* 기록.
  UID, 직원 이름, SQL 값, 원문 예외/개인정보를 시스템 파일 로그에 기록하지 않음.
  직원명 및 태그 시각은 직원 GUI 화면 및 기존 DB 결과에서 확인.
  로그 파일 초기화 실패 시 시작 차단. 실행 중 로그 쓰기 실패는 화면 경고 후
  실제 DB 결과를 유지하며 기록 실패 여부를 관리자에게 안내.
- STEP14 BackupWorker + BackupService 재사용. 시작 시 최근 유효 백업 검사,
  필요 시 SQLite online backup API 및 무결성 검사로 스냅샷 자동 생성.
  기존 폴더 구조: backup_dir/<DB 경로 해시>/snapshot-.../{snapshot.db,manifest.json}.
  백업 주기/보존 개수는 기존 config로 설정. 새 스냅샷 생성 후 보존 정책 적용.
  백업 오류가 나면 5분 이내(주기가 더 짧으면 해당 주기) 재시도.
  백업 시작 자체 실패 시 경고 후 출퇴근 허용, 관리자 확인/재시작 필요.
  백업 worker는 별도 SQLite 연결/스레드. GUI는 상태를 250ms 간격으로 읽으며
  스냅샷 파일 생성 및 검증 작업을 Tk 스레드에서 직접 수행하지 않음.
  백업 상태는 최신 상태이며 모든 시도 내역은 기존 파일 로그에 남음.
  정상 종료 시 기존 worker의 취소/최대 8초 대기 정책을 활용.

## 5. DB 오류 처리
| 상황 | 정책 |
|---|---|
| 트랜잭션 정상 커밋 | 기존 결과 로그 후 선택 초기화, 결과음 |
| 미등록/오선택/시간 이상 | 기존 실패/검토 이벤트만 기록 |
| DB_LOCKED, I/O, 제약조건 등 | 관리자 확인 안내, 입력 차단 및 재태그 금지 |
| 커밋 후 내부 예외 | 확정된 결과 한 번 표시/로그 + 오류 경고, 입력 차단 |
| 커밋 후 화면 출력 실패 | 커밋 로그 유지, 입력 차단, 자동 재실행/재처리 없음 |
| 부가 비프음 또는 백업 실패 | 이미 저장된 DB 출퇴근 결과 변경 없음 |
STEP16.3.4 공유 복구 저널 유지. 커밋 또는 표시 확인이 불명확할 때 IN_FLIGHT 유지,
재시작 시 차단. 관리자가 실제 DB 및 파일 로그, 직원 증빙을 확인한 후 STEP16.2의
기존 복구 절차를 진행해야 합니다. 저널을 임의 삭제하지 마십시오.
읽기 전용 진단: GUI 종료 후
`python cli_entry.py --config .\cli_config.json --diagnose`

## 6. 테스트
```powershell
python -m unittest discover -s tests -p "test_employee_operations.py" -v
python -m unittest discover -s tests -p "test_employee*.py" -v
python -m unittest discover -s tests -v
```
임시 SQLite 파일만 사용하며 운영 DB는 변경하지 않습니다.
새 테스트: Win32 입력 이벤트 → 실제 run_live/Service/DB, 결과 색 및 시각, 
파일 로그 개인정보 비노출, 오디오 직렬화/대기열 제한, 백업 실제 파일 생성/무결성 검증,
백업 장애/DB 쓰기 장애/커밋 후 오류/화면 오류/로그 쓰기 장애, 시간 이상 및 hold 유지.

실제 Windows RFID 장비, 스피커 및 Tkinter 그래픽 화면은 이 Linux 환경에서 시험하지
못했습니다. 아래 수동 확인이 필요합니다.
- 공백 상태 카드: 버튼 안내 + 경고음, DB 이벤트 없음.
- 등록 카드 출근 선택: 녹색 이름/시각, 기존 출근음.
- 등록 카드 퇴근 선택: 파랑 이름/시각, 기존 퇴근음.
- 미등록 카드: 적색 + 오류음, 실제 근무 기록 없음.
- 권한 있는 별도 테스트 DB에서 시스템 상태 및 로그 파일, 백업 스냅샷 확인.
- --no-sound 시 버튼 및 결과 무음, 출퇴근 기록 정상.
- --diagnose-hid의 NumLock 상태 수신 확인, 기존 CLI 동작 확인.
- 자동 백업 및 로그 파일 경로가 실제 운영 DB 파일을 덮어쓰지 않는지 확인.

## 7. Commit
feat: integrate employee GUI operational logging, audio and automated backups
