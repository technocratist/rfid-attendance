# STEP 18.11 Update — 로그인 잠금 남은 시간 실시간 표시

## 적용 기준
STEP 18.11 관리자 인증 통합 테스트까지 적용한 프로젝트에 사용하는 증분 ZIP입니다.
STEP 19.1~19.3 변경 파일과 겹치지 않으며 해당 단계의 v3 DB에서도 별도 로그인·카운트다운 확인을 수행했습니다.

## 변경 사항

- 연속 로그인 실패 5회로 잠금이 발생하면 300초부터 남은 시간을 1초마다 표시합니다.
- 기존 DB의 app_settings 인증 제한 상태(locked_until)를 읽기 전용으로 읽습니다. 기존 AuthService의 계산과 동일하게 Unix 초 기준으로 남은 시간을 산정합니다. 단순히 매번 1을 빼는 방식은 아닙니다.
- Tkinter after(1000, ...) 이벤트를 사용하며 sleep으로 GUI를 차단하지 않습니다.
- 잠금 상태에서는 아이디·비밀번호 입력창, 비밀번호 표시 및 로그인 버튼을 비활성화합니다. Enter 제출도 차단합니다.
- 재실행 시 이미 잠금 상태라면 로그인 화면이 표시되자마자 실제 남은 초부터 표시합니다. 다시 300초로 시작하지 않습니다.
- 잠금 종료 시 계정 및 DB 준비 상태를 다시 확인한 뒤 입력창과 로그인 버튼을 활성화합니다. 자동 로그인은 하지 않습니다.
- DB/제한 상태 조회 실패 또는 만료 시 계정 준비 상태 오류가 발생하면 임의로 해제하지 않고 재실행 안내를 표시합니다.
- 화면 종료 또는 전환 시 after 타이머를 취소합니다. 기존 감사 로그 저장 실패 등의 중요한 메시지를 함께 유지합니다.

## 유지되는 동작

- 기존 5회 실패 / 300초 전역 잠금 정책 (서비스 로직 변경 없음)
- auth limiter DB 설정 및 audit_logs 스키마 (마이그레이션 없음)
- 실제 로그인 성공/실패/잠금/직접 서비스 차단 등의 감사 로그
- 화면 표시 갱신으로 로그인 시도 또는 감사 이벤트가 추가되지 않음
- 직원용 CLI 및 RFID GUI 변경 없음
- 비밀번호 해싱, 세션 만료, 계정 권한 변경 없음
- 추가 패키지 없음

잠금 상태에서 로그인 버튼을 비활성화하기 때문에 새 GUI에서는 잠금 중 반복 클릭이 실제 인증 시도로 전달되지 않습니다. 기존 Service는 계속 잠금 중의 직접 인증 요청을 차단하고 기존 정책에 따라 감사 로그를 기록합니다.

## 변경 파일

- app/gui/auth_controller.py — 잠금 발생 및 로그인 화면 표시 시 countdown을 시작, 종료 시 readiness 재검사
- app/gui/auth_views.py — 로그인 폼의 시간 갱신, 입력 상태, 타이머 종료 처리
- app/services/login_lock_status.py — 읽기 전용 남은 시간 조회
- tests/test_admin_login_countdown.py — 상태/GUI/컨트롤러 회귀 테스트
- STEP18_11_COUNTDOWN_README.md, STEP18_11_COUNTDOWN_TEST_RESULTS.txt, STEP18_11_COUNTDOWN.patch

프로젝트 루트에 압축을 풀고 기존 파일을 덮어씁니다. .patch 파일은 변경 비교용이므로 ZIP과 중복 적용하지 않습니다.

## 단일 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_login_countdown.py" -v
```

기대 테스트 수: 13개. 실제 그래픽 디스플레이가 없는 환경에서는 실제 Tkinter 테스트 2개가 Skip됩니다.

## 기존 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_login.py" -v
python -m unittest discover -s tests -p "test_admin_auth_audit.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

## Windows 수동 검증

운영 DB가 아닌 이전에 사용한 관리자 테스트 DB에서 실행합니다. 실제 잠금 300초는 그대로입니다. 테스트 DB가 이미 잠금 상태라면 기존 남은 시간이 표시됩니다.

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

1. 로그인 가능한 활성 테스트 계정에 잘못된 비밀번호를 5회 입력.
2. 5번째 실패 후 300초 안내 및 로그인 버튼 비활성 확인.
3. 약 1초마다 299초, 298초 등으로 표시가 갱신되는지 확인.
4. 창을 닫고 다시 열었을 때 잠금 유지 및 실제 남은 시간 표시.
5. 5분이 지난 뒤 "로그인 제한이 해제되었습니다. 다시 로그인하세요."와 입력창 활성화 확인.
6. 올바른 비밀번호로 로그인, 대시보드 이동.
7. 최고 관리자 감사 로그에서 실제 로그인 실패/잠금/성공 이벤트 확인. countdown 조회 횟수만큼 로그가 증가하면 안 됩니다.

시스템 시계 변경, 이벤트 루프 일시 지연 등에서는 DB 잠금 종료 시각을 기준으로 표시가 보정되므로 초 단위 표시가 몇 초 건너뛸 수 있습니다. 실제 잠금의 판정 방식 자체는 변경하지 않습니다.

## Commit

```powershell
git commit -m "feat(auth): display live countdown for login lockout"
```
