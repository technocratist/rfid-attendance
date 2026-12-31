# STEP 21 PART 3: 카드 등록 회귀 테스트 잠금 격리 수정

## 적용
프로젝트 루트에 압축을 풀어 tests/ 아래 두 파일만 덮어쓴다.
STEP 20.11~20.13 및 STEP 21 PART 1~3 적용 상태 기준이며 PART 4의 출퇴근 조회 구현은 건드리지 않는다.
운영 app/, scripts/, DB, EXE 변경 없음. 스키마 v8 유지.

## 원인
RegistryTests 및 DesktopCardTests, RealCardGuiTests는 임시 DB를 사용하나
RegistrationLock의 ROOT는 운영 프로젝트를 가리켰다. 실제 프로젝트의
.runtime/attendance.lock에 대한 msvcrt.locking 실패가 AlreadyRunning으로
변환되었으며, 등록 UI는 이 예외를 사용자 메시지와 False로 처리한다.
운영 프로그램 점유 또는 실행 잠금 경로의 권한 문제를 확인해야 한다.
잠금 파일이 존재하는 것만으로 잠금이 유지되는 것은 아니다. 삭제하지 않는다.

## 변경
- 테스트에서만 RegistrationLock의 ROOT를 해당 테스트 임시 폴더로 지정하고 cleanup에서 복원.
- GUI supervisor는 기존 임시 config로 실제 진입점을 실행.
- CLI 교차 프로세스 검증은 자식 Python에서만 windows_autostart.ROOT를 같은 임시 경로로 지정한 후 실제 attendance_cli.py를 실행.
- 양쪽 subprocess의 중복 실행 종료 코드 4 및 STARTUP_ALREADY_RUNNING 메시지를 확인.
- 실제 OS 잠금 사용 유지. GUI의 runtime 및 DB별 잠금 획득/해제 확인 강화.
- 실제 화면 실패 시 원인 메시지 표시 강화.

## 테스트
PowerShell (프로젝트 루트):
python -m unittest discover -s tests -p "test_admin_card_registration_gui.py" -v
python -m unittest discover -s tests -p "test_admin_card_employee_integration.py" -v
python -m scripts.run_admin_gui_tests --require-gui

## 검증 범위
- 두 테스트 파일 compileall 통과.
- 기존 소스에서 추출한 실제 RegistrationLock 및 instance_lock과 기존 LockTests 3개를 독립 Linux harness에서 실행: 3/3 통과.
- 운영 경로 점유 모의 상태에서 별도 임시 경로가 독립적으로 잠금 획득·충돌·해제하는 시나리오 통과.
- 전체 RFID 프로젝트/Windows 실제 Tk GUI/Windows msvcrt 및 실제 CLI·GUI subprocess 통합 재테스트 미실시; 사용 환경에서 실행 필요.
