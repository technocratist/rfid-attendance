# STEP 15 — Windows 자동 실행 설정

## 설치 범위

STEP 14 백업/복구 적용 프로젝트 호환판이다.
STEP 14 최신 ZIP에 이미 포함된 실행 모듈과 동일한 코드이므로 STEP 14를 적용했다면
이 ZIP의 Python/PowerShell 파일을 다시 덮어쓸 필요는 없다.
기존 프로젝트 루트에 ZIP을 풀면 4개 파일을 추가 또는 갱신한다.
기존 attendance_cli.py, SQLite 스키마, 운영 DB, 로그 및 감사 모듈은 변경하지 않는다.
Python 3.12+, Windows 11, Windows PowerShell 5.1 기준, 외부 Python 패키지 불필요.
STEP 14는 설치되어 있어야 하며 기존 자동 실행 스크립트 등록은 직접 수행한다.

## 동작 및 중요 제약

일반 USB HID 키보드 방식의 RFID 리더는 현재 키보드 포커스를 가진 창에 입력한다.
따라서 Windows Task Scheduler의 현재 사용자 로그인 트리거와 Interactive logon,
Limited 권한으로 기존 CLI를 실행한다. PC 전원 켜짐 자체나 잠금 해제는 트리거가
아니다. 로그인 전/잠금 화면에서는 정상 태그 수신을 기대하지 말 것.
전용 Windows 사용자로 로그인하고 출퇴근 CLI가 보이는 상태 및 포커스를 유지해야
한다. 프로그램이 다른 창에 가려져 있거나 Windows가 잠겨 있으면 RFID 입력이 다른
곳으로 전달되거나 기록되지 않을 수 있다. 자동 로그인, 강제 포커스, 잠금 해제,
절전 설정 변경, 시스템 서비스 등록은 하지 않는다. 전용 단말을 물리적으로 보호하고
조직 보안 정책에 맞게 운영한다.

작업 설정:
- 현재 사용자 전용 작업 이름 RFID-Attendance-<사용자 SID>, 루트 작업 경로.
- 로그인 시 실행, 사용자 로그인 상태에서만 실행, 제한 권한, 암호 저장 없음.
- 실행 파일: 지정된 절대 경로의 python.exe (기본 .venv\Scripts\python.exe).
- 명령: -u -m scripts.windows_autostart + 등록 시 지정한 DB/지점/단말/모드.
- 작업 디렉터리: 해당 프로젝트 루트. 프로젝트/DB 경로에 공백 허용.
- IgnoreNew, 무제한 실행 시간, 배터리 전원에서도 작업 허용.
- 자동 실패 재시도 없음. 수동 Start는 -ConfirmReady가 필요하다.
- 다음 새 로그인에서는 등록 작업이 다시 실행되므로 오류 발생 시 Disable하고
  DB/로그를 먼저 검토한다. 이전 실행 실패를 영구 차단하는 별도 복구 래치는 없다.
- 기존 CLI가 정상 종료하면 0; 오류 시 기존 CLI 종료 코드를 그대로 전파한다.

Python 실행 모듈은 기존 DB를 읽기 전용으로 검사하고, 콘솔의 stdin/stdout이
TTY인지 확인하고, 프로젝트 및 DB별 파일 잠금을 확보한 뒤 attendance_cli.main()
을 같은 프로세스에서 호출한다. stdout/입력 리디렉션은 거부한다. 포커스 자체는
자동으로 검증하지 못한다. 로컬 디스크에서 사용한다.
.runtime/attendance.lock 및 <DB 파일명>.rfid-launcher.lock은 프로세스가 보유하는
잠금의 표시 파일이다. 파일이 남아 있어도 정상이며 프로세스 종료 시 OS가 잠금을
해제한다. 삭제하지 않는다. 잠금은 이 공통 실행 모듈을 사용하는 프로세스에만 적용되며
기존 attendance_cli.py를 직접 실행하는 것까지 방지하지는 못한다. 기존 CLI의 직접
실행을 종료한 뒤 등록/시작하고 이후 수동 실행도 이 런처를 사용한다.
동일 지점/장치에서 다른 PC나 다른 비협조적 프로세스로 동시에 기록하지 않는다.

## 1. 준비

같은 Windows 사용자로 Windows PowerShell을 열고 프로젝트 루트로 이동한다.
이미 Python 3.12+ 가상환경이 있으면 그대로 사용한다.
없을 때만 다음을 실행한다.

    py -3.12 -m venv .venv

프로젝트 및 DB 경로는 고정된 로컬 폴더로 정한다. 예시 DB와 코드는 STEP 10에서
이미 생성한 격리된 테스트 DB 기준이다. 신규 운영 DB를 자동 생성하지 않는다.
실제 운영 DB/지점/단말 지정은 운영 준비 후에만 한다.

PowerShell 실행 정책이 사용자 스크립트를 차단하면 파일 내용을 먼저 확인하고,
조직 정책이 허용하는 경우 해당 파일만 Unblock-File로 차단 해제한다.

    Unblock-File -LiteralPath .\windows\manage_autostart.ps1
    Set-ExecutionPolicy -Scope Process RemoteSigned

Process는 현재 PowerShell 프로세스에만 적용된다. 조직 정책으로 실행이 제한되는
경우 우회하지 말고 관리자에게 문의한다. 관리자 권한/SYSTEM으로 실행할 필요가
없도록 구성했지만 PC의 작업 스케줄러 접근 정책에 따라 등록 권한이 필요할 수도 있다.

## 2. 읽기 전용 사전 검사

    .\.venv\Scripts\python.exe -m scripts.windows_autostart --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --mode TEST --check

STARTUP_CHECK_OK를 확인한다. --check는 태그 이벤트를 저장하지 않고 잠금도
생성하지 않는다. DB 스키마/지점/단말/필수 설정 확인만 수행하며 하드웨어 연결,
실행 권한 및 로그 파일 쓰기 성공까지 보장하지 않는다.

## 3. 자동 실행 등록 및 테스트

    .\windows\manage_autostart.ps1 -Action Register -DbPath .\data\attendance_hardware_test.db -BranchCode TEST-BR-001 -DeviceCode TEST-DEV-001 -Mode TEST

TEST에는 실제 태그 원본/검토 이벤트가 저장될 수 있지만 정상 출퇴근 세션은
생성되지 않는다. 반드시 분리된 테스트 DB를 사용한다. 실제 HID 모드는 정상
출퇴근 DB 상태를 변경한다. HID 동작 확인도 먼저 동일 격리 테스트 DB에서 수행한다.
TEST/HID는 등록 시 명시적으로 하나를 선택해야 한다.
기본 가상환경이 없고 별도 Python 3.12를 사용하면 Register에
-PythonPath "C:\확인한경로\python.exe"를 추가한다. pythonw.exe/py.exe는 사용하지 않는다.
NoSound 옵션은 선택적으로 음향을 비활성화한다 (PowerShell: -NoSound).

기존 같은 이름의 작업은 자동 덮어쓰기하지 않는다.
등록은 다음 로그인에서 시작하고, 등록만으로 즉시 실행하지 않는다.

    .\windows\manage_autostart.ps1 -Action Start -ConfirmReady
    .\windows\manage_autostart.ps1 -Action Status

콘솔 창이 실제 나타나는지, DB_READY에 해당하는 기존 시작 화면과 태그 대기
프롬프트가 표시되는지, 포커스가 유지되는지 확인한다. Status의 Running은
프로세스 상태만 나타내므로 정상 입력 수신 여부는 별도 확인한다.
실제 카드 태그, 비프음, 저장 결과를 검사한 뒤 로그아웃/로그인하여 자동 실행도 확인한다.
작업 스케줄러 GUI(taskschd.msc) > 작업 스케줄러 라이브러리에서도 확인 가능하다.

## 4. 운영 전환 또는 설정 변경

먼저 future trigger를 비활성화한다.

    .\windows\manage_autostart.ps1 -Action Disable

CLI에서 태그 대기 상태일 때 Ctrl+C로 종료하고 APP_STOP 및 최근 DB 기록을 확인한다.
처리 도중 강제 종료하지 않는다. 기존 CLI가 오류로 끝났다면 attendance.log,
error.log의 COMMIT 상태 및 DB를 대조하고 중복 태그하지 않는다.

    .\windows\manage_autostart.ps1 -Action Status
    .\windows\manage_autostart.ps1 -Action Remove -ConfirmReady

Remove는 등록 작업만 제거한다. DB/로그/Python 파일을 삭제하지 않는다.
실제로 콘솔이 종료되었는지 확인한 후 사용한다; Running/Queued 상태는 거부한다.
운영 DB가 존재하고 코드가 등록되었을 때 실제 값으로 Register를 다시 실행한다.

    .\windows\manage_autostart.ps1 -Action Register -DbPath .\data\attendance.db -BranchCode "실제지점코드" -DeviceCode "실제단말기코드" -Mode HID
    .\windows\manage_autostart.ps1 -Action Start -ConfirmReady

작업을 일시 비활성화하고 기존 설정을 그대로 재사용할 때:

    .\windows\manage_autostart.ps1 -Action Enable

프로젝트/DB/가상환경을 이동해야 할 때는 이동 전에 Disable→정상 종료→Remove한 뒤
새 경로에서 다시 등록한다. 기존 프로젝트와 다른 위치에서는 작업 관리를 거부한다.

## 4-A. STEP 14 백업 연동

기본적으로 CLI가 실행되는 동안 60분마다 온라인 백업을 수행하고 최근 168개를
보관한다. 기본 백업 위치를 유지하면 기존 STEP 15 등록 작업은 그대로 사용 가능하다.
백업 저장 위치/주기/개수를 변경할 경우 위의 안전한 중지 및 Remove 절차 이후 재등록한다.
예시 외장 드라이브의 디렉터리는 미리 만들고 쓰기 권한을 확인한다.

    .\windows\manage_autostart.ps1 -Action Register -DbPath .\data\attendance_hardware_test.db -BranchCode TEST-BR-001 -DeviceCode TEST-DEV-001 -Mode TEST -BackupDir "E:\RFID_Backups" -BackupIntervalMinutes 60 -BackupKeep 168

- BackupDir: 선택, 기본 DB 부모 폴더/backups
- BackupIntervalMinutes: 1~10080, 기본 60
- BackupKeep: 1~10000, 기본 168

백업 주기 및 보관 정책과 실제 백업/복구 절차는 STEP14_README.md를 참조한다.
PC나 CLI가 종료/절전 상태이면 자동 백업은 실행되지 않는다. 백업 오류는 기존
로그 파일에 남으며 CLI 종료를 직접 유발하지 않는다.

## 5. 수동 실행

스케줄러 밖에서 실행할 경우도 기존 attendance_cli.py 대신 같은 런처를 사용한다.
다음 명령은 별도 테스트 DB의 예시다.

    .\.venv\Scripts\python.exe -u -m scripts.windows_autostart --db data/attendance_hardware_test.db --branch-code TEST-BR-001 --device-code TEST-DEV-001 --mode TEST

## 6. 오류 확인

    .\windows\manage_autostart.ps1 -Action Status
    Get-Content .\logs\attendance.log -Tail 30
    Get-Content .\logs\error.log -Tail 30

Task Scheduler LastTaskResult는 원시 작업 결과 값이다. 기존 CLI의 실행 결과와
런처 오류 코드는 다음과 같다. 작업 스케줄러 자체의 상태/오류 값도 표시될 수 있다.
- 0: 정상 종료 또는 사전 검사 성공.
- 1: 기존 CLI 처리 오류.
- 2: 런처 설정/DB 검사 또는 인자 오류.
- 3: 콘솔 입력/출력 필수 (리디렉션 또는 비대화형).
- 4: 런처 잠금 획득 실패(중복 실행 가능성 또는 잠금 오류).
- 5: 런처 파일 입출력 오류.
- 130: 기존 CLI 처리 중 인터럽트.

런처에서 사전 검사/콘솔/잠금 오류가 나면 STEP 12 운영 로그 초기화 전이므로
콘솔 메시지와 Task Scheduler 결과를 확인한다. Start에서 창이 바로 사라지는
경우 동일 사용자와 프로젝트 루트에서 수동 --check 및 런처를 실행하여 원인을
확인한다. Task Scheduler에 요청했다고 실제 콘솔이 표시되었다는 뜻은 아니다.

## 7. 검증

    python -m unittest discover -s tests -p test_windows_autostart.py -v
    python -m unittest discover -s tests -v

원본 STEP 15에서 126개 통과. STEP 14 통합 호환판의 자동 실행 테스트 18개 통과(백업 설정 전달 테스트 추가).
앞서 실행한 통합 회귀 테스트는 240개 구성 중 220개 통과, GUI 20개 생략.
Linux Python 3.12에서 실제 프로세스 간 파일 잠금/비정상 종료 시 잠금 해제,
Linux 가상 터미널에서 기존 CLI 연동, TEST REVIEW 및 HID CHECK_IN,
파일 DB integrity_check=ok, foreign_key_check 0건 확인.
Windows PowerShell 5.1 실행 환경이 없으므로 실제 Windows 작업 등록,
Windows msvcrt 잠금 분기, 사용자 로그인 트리거 실행 및 물리 RFID/비프음은 미검증.
Windows에서 먼저 위 격리 DB 테스트와 Task Scheduler 확인 절차를 수행한다.
