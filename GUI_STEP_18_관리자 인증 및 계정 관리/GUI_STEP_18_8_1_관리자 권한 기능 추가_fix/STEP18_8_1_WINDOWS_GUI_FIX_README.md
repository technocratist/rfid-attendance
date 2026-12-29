# STEP 18.8.1 — 관리자 계정 관리 GUI 회귀 오류 수정

## 적용 대상
직전 STEP 18.8.1 v2 권한 패치가 이미 적용된 프로젝트입니다. 기존 파일을
모두 덮어쓰지 말고 이 ZIP에 들어 있는 변경 파일만 적용합니다. 사용자 PC에서
별도로 수정한 부분이 있으면 동봉한 `STEP18_8_1_WINDOWS_GUI_FIX.patch`를 참고해
필요한 부분만 병합합니다. 특히 기존 `tests/test_admin_account_management.py`는
사용자 수정본을 그대로 보존합니다.

## 원인과 변경 사항
- `AdminAccountsDialog._register(self)`가 `tkinter.Misc._register(func, ...)`와
  충돌하여 Toplevel 생성이 실패하고, 컨트롤러의 오류 처리에 의해 로그아웃됨.
  실제 재현: `TypeError: AdminAccountsDialog._register() takes 1 positional argument but 2 were given`.
- 등록 핸들러를 `_submit_registration()`으로 이름 변경. 버튼과 Enter 연결도 변경.
- 시스템 상태 표시 기대값을 `v1 (지원 v1/v2)`로 맞춤. Service/UI 표시 정책은 변경하지 않음.
- 신규 headless 회귀 테스트에서 Tk WM 프로토콜 callback 등록 경로와 Enter 연결을 검증.
- v1->v2 마이그레이션에서 기존 비활성 상태 및 암호 해시 보존, 최고 관리자만 재활성화,
  재활성화된 일반 관리자 로그인 가능 여부를 검증.
- 실제 Tk 테스트에서 최고 관리자 창 열기, 보호 버튼, 일반 관리자 활성화·등록·삭제,
  일반 관리자 로그인 및 계정 관리 접근 제한을 검증하도록 보강.

## DB와 계정 상태
사용자가 조회한 관리자 테스트 DB:
`admin = SUPER_ADMIN, is_active=1`, `admin2/admin3 = ADMIN, is_active=0`.
셋 모두 논리 삭제되지 않음. 일반 관리자 로그인 실패는 비활성 계정의 정상적인 차단임.
DB 마이그레이션은 기존 계정 비활성 상태를 보존함.

이 패치에는 DB 파일, 스키마, 마이그레이션, Service/Repository 변경이 없습니다.
`attendance.db`, `attendance_hardware_test.db`를 v2로 갱신하지 않습니다.
이미 v2인 `$testDb`에 다시 마이그레이션할 필요 없습니다.
기존 비밀번호를 바꾸거나 관리자 계정을 다시 등록할 필요도 없습니다.

## 적용 및 Windows 테스트

프로젝트 루트에서 기존 관리자 GUI를 정상 종료하고 소스를 병합합니다.
단독 테스트:

```powershell
python -m unittest discover -s tests -p "test_admin_accounts_dialog_regression.py" -v
python -m unittest discover -s tests -p "test_admin_roles_v2.py" -v
python -m unittest discover -s tests -p "test_admin_account_management.py" -v
```

실제 GUI 테스트를 포함하는 관리자 통합 테스트:

```powershell
python -m scripts.run_admin_gui_tests --require-gui
```

기존 v2 테스트 DB로 수동 확인:

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

1. 기존 admin 계정으로 로그인한다.
2. 관리자 계정 버튼을 눌러 창이 정상적으로 열리는지 확인한다.
3. admin2를 선택하고 활성화(확인). admin3도 동일하게 처리한다.
4. admin 로그아웃 -> admin2 성공 로그인 -> 관리자 계정 버튼 미표시 확인.
5. admin2 로그아웃 -> admin3 성공 로그인 -> 관리자 계정 버튼 미표시 확인.
6. admin으로 돌아와 최고 관리자 자신의 비활성화/삭제 버튼 비활성 확인.
7. 삭제 테스트는 새 임시 일반 관리자(예: admin4)로 진행한다.
   삭제하면 계정 명부에 나타나지 않아야 하며 기존 ID는 재사용할 수 없다.

로그인 실패 제한이 이미 동작했다면 표시되는 남은 잠금 시간이 끝날 때까지 기다린다.
비활성 계정은 활성화 전까지 올바른 비밀번호로도 로그인할 수 없다.
정상적인 관리자 조작을 통해 활성화하고 SQL을 직접 사용해 상태를 변경하지 않는다.

## 커밋 메시지 제안
`fix(admin): resolve Tkinter account dialog callback collision`

## 검증 범위
실제 Windows GUI는 사용자 Windows 환경에서 검증해야 합니다. 이 작업 환경에는 그래픽
디스플레이가 없으므로 실제 Tk 창을 열어야 하는 테스트가 건너뛰어집니다.

- Headless callback regression: 2/2 PASS.
- STEP 18.8.1: 20 tests, 19 PASS, 1 skipped, 0 failures/errors.
- Admin integration: 470 tests, 389 PASS, 81 skipped, 0 failures/errors (200.719 seconds).
