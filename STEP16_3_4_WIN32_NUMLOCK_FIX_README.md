# STEP16.3.4 Windows NumLock HID hotfix

## 적용
이 패치는 바로 이전 STEP16.3.4 HID 보완판이 적용된 프로젝트에 덮어씁니다.
GUI와 CLI의 실행 프로세스를 종료한 상태로 프로젝트 루트에 압축을 해제하면 됩니다.
변경 대상: app/employee_gui/rfid_input.py 및 tests/test_employee_rfid.py.
DB, Service, Repository, CLI, cli_config.json은 변경하지 않습니다. 추가 의존성도 없습니다.

## 원인
사용자 Windows 진단 로그에서 UID 문자와 Enter 이벤트는 모두 수신되었으나
state=0x8이었습니다. 기존 조건 state & (0x4 | 0x8 | 0x20000)은
모든 이벤트를 단축키로 분류해 버렸습니다.
Tk의 Win32 백엔드에서 0x8은 NumLock이고, Alt는 0x20000입니다.
X11에서 0x8은 통상 Alt입니다. Tk 백엔드를 tk windowingsystem으로
감지하고 Win32에서는 차단 마스크 0x20004, 그 외에는 기존 마스크 0x2000c를 사용합니다.
Ctrl/Alt 실제 단축키 차단 및 기존 UID 프레임 검증은 유지했습니다.

## 테스트/실행
1. DB 없는 진단:
   python attendance_gui.py --diagnose-hid
   시작 로그에 HID BACKEND: win32 shortcut_mask=0x20004가 표시되어야 합니다.
   창을 활성화하고 카드를 태그하면 UID 자리 수 + Enter 수신 정상 (DB 미저장) 표시.
   state=0x8은 NumLock 상태이므로 그대로 표시되는 것이 정상입니다.
2. 진단 종료 후 테스트 DB 대상으로 기존 설정 실행:
   python attendance_gui.py --config .\cli_config.json
   버튼 없이 카드 태그: "버튼을 눌러주세요." / 이벤트·근무 DB 기록 없음.
   출근/퇴근 버튼 선택 후 태그: 해당 동작만 처리하고 선택 초기화.
3. 테스트:
   python -m unittest discover -s tests -p "test_employee*.py" -v
   python -m unittest discover -s tests -v

현장 장비에서 실제 구동을 확인하지는 못했습니다. Windows 이벤트 시퀀스를 모의 입력하여
실제 HID 어댑터, Controller, Service, 임시 SQLite DB를 사용하는 통합 테스트를 추가했습니다.
