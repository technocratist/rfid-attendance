# STEP 11 — 시스템 시간 관리

## 설치
STEP 01~10이 적용된 프로젝트 루트에 이 ZIP을 풀어 동일 경로 파일을 덮어쓴다.
Python 3.12+, 기존 SQLite schema_v1.sql (user_version=1), 외부 패키지 없음.
스키마 파일과 기존 운영 DB를 교체/초기화하지 않는다.

## 정책
- UTC epoch 정수 초를 저장하고 KST(UTC+9)로 표시한다.
- 시작 시점과 직전 태그의 Wall Clock/Monotonic Clock 경과시간을 비교한다.
- 차이가 5초를 초과하거나 어느 시계가 역행하면 SUSPECT로 분류한다.
- 단말기의 마지막 LOCAL/VERIFIED 이벤트보다 과거라면 재시작 후에도 차단한다.
- 기존 직원/세션 역행 검사도 SUSPECT 차단으로 연결한다.
- SUSPECT는 유효 UID이면 REVIEW, 무효 UID이면 INVALID(시간 이상 사유도 포함).
- clock_hold:<device_id>라는 app_settings 행을 이벤트와 같은 트랜잭션에 저장한다.
- SUSPECT 입력은 출퇴근 세션을 생성/갱신하지 않는다. 원본 UID 및 OS 시각은 보존한다.
- VERIFIED는 외부 신뢰 시각 검증용 예약 상태다. 이번 구현은 자동 생성하지 않는다.
- 정상 중복 태그, 야간근무 정책 및 CLI 명령은 이전 단계와 동일하다.

## 확인
운영 DB 대신 STEP 10 테스트 DB를 사용한다.

    python -m unittest discover -s tests -v
    python -m scripts.clock_status
    python attendance_cli.py --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --hid

Windows 진단은 w32tm.exe /query /status의 원본 결과를 보여준다.
동기화/시스템 변경/네트워크 요청은 앱이 스스로 실행하지 않는다.
Windows 날짜 및 시간 설정에서 자동 시간 설정, 동기화 상태를 확인한다.

## 시간 이상 복구 (운영 담당자)
1. CLI를 종료하고 Windows 시각을 신뢰 가능한 시각과 대조한다.
2. 잘못된 시각을 교정하고 다시 상태를 점검한다.
3. DB를 백업한다. SUSPECT 이벤트 및 미종료 세션을 실제 근무 기록과 대조한다.
   REVIEW 이벤트는 일부러 직원 지급 관계가 연결되지 않을 수 있다.
   자동 정정/급여 반영 금지. 기존 기록 변경 기능은 이번 단계에 포함하지 않는다.
4. 차단 해제는 운영자가 검토 완료 후에만 실행한다. OS/DB 접근 권한을 제한한다.

    python -m scripts.release_clock_hold --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --reason "시간 동기화 및 검토 완료" --confirm-checked

5. CLI를 재시작한다. 해제 사유는 audit_logs에 SYSTEM으로 기록된다.
   운영자 인증 기능은 후속 구현 사항이며 해제 툴은 OS 접근 권한을 신뢰한다.
   마지막 LOCAL/VERIFIED 이벤트보다 시각이 과거라면 해제를 거부한다.
   SUSPECT 이벤트는 보존되며 해제 후 자동으로 출퇴근 세션으로 전환하지 않는다.

    SELECT tagged_at, clock_quality, outcome, reason
    FROM attendance_events WHERE clock_quality='SUSPECT';
    SELECT setting_key,value_json FROM app_settings WHERE setting_key LIKE 'clock_hold:%';

## 한계
- 5초 기준은 정책 초기값이며 초 단위 시간 정밀도 때문에 약 1초 오차가 있을 수 있다.
- 감시는 태그 수신 시 수행한다. 프로그램 정지 상태, 시작 전부터 잘못된 절대 시각,
  태그 사이의 변경 후 원상복구, 재시작 중의 시간 급증은 완전하게 탐지할 수 없다.
- 단말별 차단이며 프로그램 단일 인스턴스를 전제로 한다.
- 절전 복귀 등 타이머 동작 차이가 오탐을 만들 수 있다. 의심 시 운영자 검토가 필요하다.
- 운영체제 권한을 가진 사람의 시스템 시각/DB 조작을 막는 보안 경계가 아니다.
- 실제 Windows Time Service, RFID 장비, 스피커는 사용자 PC에서 확인한다.
