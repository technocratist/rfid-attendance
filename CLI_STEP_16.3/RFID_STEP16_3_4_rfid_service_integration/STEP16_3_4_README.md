# STEP 16.3.4 — RFID 입력 및 출퇴근 Service 연동

## 1. 적용
STEP 16.3.1 → 16.3.2 → 16.3.3까지 적용된 프로젝트 루트에 이 ZIP을 풀고
같은 경로의 소스 파일을 덮어씁니다. 기존 `data/attendance.db`, 테스트 DB, `cli_config.json`,
스키마, CLI 소스 및 다른 설정은 변경하지 않습니다. ZIP에는 DB 및 개인 정보가 없습니다.
추가 pip 패키지는 필요 없습니다. Tkinter 및 기존 CLI 의존성이 설치되어 있어야 합니다.

| 파일 | 역할 |
| --- | --- |
| attendance_gui.py | 라이브 및 미리보기 엔트리 |
| app/employee_gui/rfid_input.py | Tkinter의 창 내부 전용 HID 키 수집, Enter 프레이밍 |
| app/employee_gui/session.py | 기존 설정 검증, 공유 잠금, 복구 저널, DB 스레드 및 Service |
| app/employee_gui/controller.py | 버튼 선택 소비, Service 요청, 결과 로그 및 오류 차단 |
| app/employee_gui/main_window.py | 기존 UI 유지, 실제 DB 상태/입력모드 표시, 선택 토큰 및 차단 상태 |
| tests/test_employee_gui.py | 명시적 미리보기 엔트리 테스트 |
| tests/test_employee_rfid.py | HID, 컨트롤러, 격리 DB 연동, 락/저널 테스트 |

## 2. 실행 (Windows PowerShell)
1. 기존 CLI/EXE를 태그 대기 상태에서 Ctrl+C로 정상 종료합니다. 작업 스케줄러가 켜져
   있다면 먼저 등록했던 방식에 맞게 자동 시작을 비활성화합니다. STEP16.2 EXE 방식의 예:
   ` .\windows\manage_cli_exe.ps1 -Action Disable ` (기존 등록 설정과 동일한 인수 필요).
   비활성화는 현재 실행 중인 프로세스 종료와 별개입니다. STEP15 소스 자동실행 방식이면
   기존 STEP15 관리 스크립트를 사용합니다.
2. 새 코드를 적용하고 기존 venv를 활성화합니다.
3. UI만 확인하려면:
   `python attendance_gui.py --preview`
   (이 경우 RFID/DB 연동은 하지 않음).
4. RFID/DB 연동:
   `python attendance_gui.py --config .\cli_config.json`
   프로젝트 루트의 cli_config.json을 쓰는 경우 `python attendance_gui.py`만 실행해도 됩니다.
   파일이 **없는 경우에만** 예제를 복사하고 필요한 값을 설정:
   `Copy-Item .\cli_config.example.json .\cli_config.json`
   DB 경로, 지점·단말 코드를 기존 DB와 일치시키십시오. 설정 상대경로는 설정 파일 기준입니다.
   처음에는 반드시 실제 운영 DB와 분리된 테스트 DB를 사용하세요.
   - mode=TEST: RFID 키 입력을 검토 이벤트(MANUAL_TEST)로 저장, 근무 기록 생성/종료 없음.
   - mode=HID: 실제 출퇴근 기록 변경. 테스트 DB에서도 실제로 기록이 바뀝니다.
   - no_sound=true 또는 --no-sound: 기존 버튼 클릭음 비활성화.
   없는 DB, 잘못된 설정/스키마/비활성 단말은 시작 거부. 자동 DB 생성 또는 마이그레이션 없음.

## 3. 동작
- RFID 리더기는 USB HID 키보드 방식, UID 문자열 + Enter 또는 Keypad Enter 설정이어야 합니다.
  기존 설치 방식처럼 직원 GUI 창이 활성화되어 있어야 합니다. OS 전역 키보드 훅은 사용하지
  않으며 다른 창의 키 입력을 수집하지 않습니다. 일반 키보드로 입력한 동일 UID도 구별할 수
  없으므로 운영 PC에 키보드 접근 통제와 관리자 관리가 필요합니다.
- 기존 출근/퇴근 버튼 선택 시 GUI 내부 포커스를 설정하고 10초 동안 태그를 대기합니다.
  같은 버튼 재클릭, Escape, 창이 비활성화되거나 숨겨짐, 선택 시간 초과 시 선택 취소.
  한 번의 UID+Enter 입력으로 선택을 소비하고 처리 중에는 추가 입력을 무시합니다.
- 첫 UID 문자에 선택 상태의 세대 토큰을 기록합니다. 입력 도중 선택을 변경하면 거부.
  128자 제한(기존 파서), 문자 간 1초/전체 프레임 3초를 넘기면 Enter까지 거부 상태 유지;
  잘린 UID를 정상 카드로 오인하지 않도록 합니다. Enter 누락 후에는 첫 다음 Enter에서
  불완전 프레임을 버린 뒤 버튼을 다시 선택하고 태그합니다.
- 미선택 태그는 화면 로그에 "버튼을 눌러주세요." 표시 후 종료.
  이 경우 파서/Service 미호출, attendance_events 및 attendance_records 저장 없음.
- 선택 태그는 기존 정규화 파서와 `AttendanceService.process(scan, action=...)` 호출.
  출근은 CHECK_IN, 퇴근은 CHECK_OUT만 전달하며 AUTO로 폴백하지 않습니다.
- 실제 저장 결과에서 이름, 시스템 태그 시각(한국 시간), 처리 결과 표시.
  출근 완료/퇴근 완료 및 오류/검토 색상은 기존 직원용 로그 스타일 사용.
  정상 처리 및 반환된 거부 결과 후 선택 초기화. 미선택 재태그가 다음 출근으로 전환되지 않음.
- DB 작업은 단일 별도 스레드로 수행(그 스레드 내부에서 SQLite 연결 생성·사용·종료).
  Tkinter 메인 스레드는 결과를 25ms 간격 폴링하여 UI만 업데이트.
  진행 중 정상 창 종료를 거부하고 완료 이후 종료 가능.
- STEP16.3.1의 중복 태그 판정, 이미 출근 상태의 추가 출근 방지, 미출근 상태의 퇴근 방지,
  야간/시간 이상, 미등록·비활성 카드, MANUAL_TEST 정책을 수정하지 않고 그대로 사용.

## 4. 잠금 및 복구
- 기존 STEP15/16.2 실행 잠금 및 DB별 잠금 공유: 공식 CLI 런처와 GUI, GUI와 다른 GUI의
  동시 사용 차단. 직접 `python attendance_cli.py` 같은 잠금을 우회하는 방법은 여전히
  동시 실행이 가능하므로 사용 전에 모든 CLI를 종료해야 합니다.
- 기존 CLI 복구 저널에 IN_FLIGHT → IDLE(확정된 처리 결과가 GUI에 표시된 후) 기록.
  정상 종료 CLEAN. 미확인 결과는 IN_FLIGHT 유지하여 다음 시작 차단.
  자동 재전송/재태그/강제 복구 승인 없음. 관리자가 실제 DB의 출퇴근 기록 및 이벤트를
  확인한 뒤 기존 STEP16.2 복구 절차로 처리해야 합니다. 저널을 임의 삭제하지 마십시오.
- DB 오류 또는 커밋 이후 내부 오류는 결과가 불명확할 수 있으므로 버튼을 차단하고
  관리자에게 안내합니다. 저장 여부를 확인하지 않고 다시 찍지 마십시오.

## 5. 이번 단계에 포함하지 않은 기능
STEP16.3.5에서 GUI 처리 결과별 비프음, 파일 로그 및 운영 백업 등 후속 통합.
STEP16.3.6 이후 Windows EXE/자동 실행/자동 재실행 등 배포 기능.
현재는 기존 클릭 비프음 유지. 결과 비프음, GUI 자체 자동 백업 및 자동 재실행은 없음.
CLI 동작 및 DB 스키마 변경 없음.

## 6. 테스트
프로젝트 루트에서:
```powershell
python -m unittest discover -s tests -p "test_employee_rfid.py" -v
python -m unittest discover -s tests -p "test_employee_gui*.py" -v
python -m unittest discover -s tests -v
```
실제 테스트 동작은 임시 SQLite DB에서 진행되어 운영 DB를 건드리지 않습니다.
GUI가 없는 Linux 환경에서는 표시 장치가 필요한 Tk 테스트와 Windows 전용 테스트가 skip 될
수 있습니다. 반드시 Windows PC에서 물리 리더기로 아래 항목을 확인하십시오.

| 순서 | 동작 | 기대 결과 |
| --- | --- | --- |
| 1 | 아무 버튼도 누르지 않고 등록 카드 태그 | 버튼을 눌러주세요. DB 이벤트/근무 기록 없음 |
| 2 | 출근 클릭, 등록 카드 태그 (HID·테스트 DB) | 이름·시간·출근 완료, OPEN 기록, 선택 초기화 |
| 3 | 3초 이상 기다렸다가 버튼 없이 재태그 | 버튼을 눌러주세요. 추가 기록 없음 |
| 4 | 중복 판정 구간 이후 출근 클릭 후 동일 카드 태그 | 이미 출근 상태, OPEN 추가 없음 |
| 5 | 퇴근 클릭 후 동일 카드 태그 | 퇴근 완료, CLOSED 기록, 선택 초기화 |
| 6 | 3초 뒤 버튼 없이 재태그 | 새 출근 처리 없음 |
| 7 | 퇴근 클릭 후 미출근 카드 태그 | 진행 중인 출근 기록 없음 |
| 8 | 버튼 선택 후 미등록 카드 태그 | 미등록 카드, 근무 기록 변경 없음 |
| 9 | 선택 후 10초 경과 또는 다른 창으로 전환 | 선택 취소, 태그 시 출퇴근 처리 없음 |
| 10 | TEST 설정으로 출근/퇴근 선택 태그 | 검토 이벤트만 저장, 실제 근무 기록 변경 없음 |
| 11 | GUI 실행 중 공식 CLI 런처 실행 | 중복 실행 차단 |
| 12 | GUI 정상 종료, 공식 CLI 실행 | 잠금 해제, 종전 CLI 동작 유지 |

STEP 16.3.4 commit: `feat: connect employee GUI HID input to explicit attendance service`
