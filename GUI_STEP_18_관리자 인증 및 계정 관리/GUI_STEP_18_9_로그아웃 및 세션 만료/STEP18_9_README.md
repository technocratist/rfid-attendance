# STEP 18.9 — 로그아웃 및 세션 만료

## 적용

STEP 18.8까지 반영된 프로젝트 루트에 ZIP의 폴더 구조대로 덮어씁니다.
관리자 GUI를 종료한 상태에서 적용한 뒤 재실행합니다.
변경 소스, 테스트 및 설명서만 포함된 패치이며 DB 파일은 포함하지 않습니다.

- DB 스키마 v1, 관리자 계정, 비밀번호 해시, 근태 데이터 그대로 유지.
- DB 초기화나 마이그레이션, 추가 패키지 설치 불필요.
- 기존 직원용 RFID CLI·GUI, 출퇴근 서비스/Repository, 백업, 자동 실행 설정 변경 없음.
- STEP 18.10의 로그인/로그아웃 감사 로그 확대는 이번 범위가 아님. 기존 계정 변경 감사 로그와 로그인 실패 제한은 유지.

## 정책

| 항목 | 설정 |
| --- | --- |
| 자동 로그아웃 기본 시간 | 마지막 유효 활동 이후 15분(900초) |
| 실행 시 사용자 지정 | --idle-timeout-seconds 1~86400 |
| 시간 기준 | time.monotonic(), 시스템 벽시계와 분리 |
| 유효 활동 | 로그인 상태인 관리자 GUI 위젯에 전달되는 키 입력·마우스 버튼 입력·스크롤 |
| 무효 활동 | 단순 마우스 이동, 포커스 변화, 화면 Map, 시스템 시간 표시, 자동 조회, 보호된 작업의 세션 검증, 다른 프로그램의 입력 |
| 대상 | 현재 관리자 GUI 프로세스의 발급된 로그인 세션 |
| 일반 세션 상태 검사 | 최대 5초 간격 또는 남은 만료 시간 중 더 짧은 간격 |
| 세션 만료 | 관리자 화면 및 모달 종료, 메모리 세션·자격증명 검증 상태·유휴 시간·콜백 초기화, 로그인 화면 복귀 |

관리자 GUI 이외의 키 입력을 읽지 않습니다. HID 리더기가 관리자 GUI의 포커스를 가진
위젯에 키 입력을 전달하는 경우에도 일반 키 입력으로 인식합니다.
단순히 화면을 읽기만 하거나 마우스를 움직이는 것은 활동에 포함하지 않습니다.

세션 만료는 로컬 앱의 권한 제어이지 Windows 잠금이나 DB 파일 접근 권한 제어가 아닙니다.
GUI 이벤트 루프 정지, DB 대기 및 절전 상태에서는 화면 전환 실행이 지연될 수 있고,
절전 구간의 경과 시간 포함 여부는 운영체제 monotonic 구현에 따릅니다.
정상적으로 동작하는 GUI에서는 유휴 마감 시점에 가까운 타이머를 사용하고,
그와 독립적으로 보호된 서비스를 호출할 때에도 만료 여부를 확인하므로
타이머가 늦어져도 만료된 세션으로 이후 관리 요청을 시작하거나 활동으로 부활시킬 수 없습니다.
이미 최종 권한 검사를 통과하여 실행 중인 원자적 DB 트랜잭션은 강제 중단하지 않습니다.
기존 앱에서는 인증된 단일 Tk 메인 이벤트 루프에서 Service를 호출합니다.

## 구성

| 파일 | 역할 |
| --- | --- |
| app/models/auth.py | 기본 만료 시간, 입력 범위 검증, SessionExpired 오류 |
| app/services/auth_service.py | monotonic 기준 세션 유휴 시간·만료·초기화, DB 접근 전/후 검증, 활동 갱신 |
| app/services/admin_session_access.py | 현재 발급된 세션에 결합한 활동 갱신 및 잔여 시간 조회 |
| app/gui/context.py | GUI 설정에 만료 시간 전달 |
| app/gui/bootstrap.py | --idle-timeout-seconds 실행 옵션 |
| app/gui/auth_controller.py | 기존 계정 상태 확인 주기와 만료 타이머 통합, 로그아웃 UI 및 모달 정리 |
| app/gui/session_activity.py | 로그인별 Tk bindtag 기반 입력 이벤트 추적 및 정리, 동적 화면·팝업 지원 |
| tests/test_admin_idle_session.py | 정책, 서비스, 컨트롤러, Tk 입력 추적 및 재로그인 테스트 |
| tests/test_admin_session.py | 기존 벽시계 변경 검증 테스트 이름 명확화 (검증 내용 동일) |

로그인 성공 → 타이머 시작 → 입력으로 유휴 기준 시점 갱신
→ 만료 또는 로그아웃 → 세션 초기화 → 타이머/현재 화면/팝업 정리 → 로그인 화면.

로그인 이후 기존 DB 소유 계정의 활성 상태, 자격증명, 계정 변경 revision 검사도 계속 동작합니다.
이전 세션에 결합된 타이머·입력·팝업 콜백으로 새로운 로그인 세션을 연장하거나 종료할 수 없습니다.
신규 계정 가입은 기존 최초 관리자 가입 및 로그인 후 추가 등록 방식 그대로 유지합니다.

## 실행 및 수동 검증 (PowerShell)

STEP 18에서 사용하던 테스트 DB와 등록한 관리자 계정을 사용합니다.
`$testDb`는 기존 테스트 DB의 정확한 경로가 설정된 변수여야 합니다.
전체 경로를 직접 넣어도 됩니다.

테스트 전용 10초 유휴 만료:

```powershell
python admin_gui.py --db "$testDb" --branch-code BR --idle-timeout-seconds 10
```

| 순서 | 조작 | 기대 결과 |
| --- | --- | --- |
| 1 | 로그인 | 대시보드 표시, 타이머 시작 |
| 2 | 상단 로그아웃 클릭 | 로그인 화면, "로그아웃되었습니다" 표시 |
| 3 | 재로그인 후 아무 입력 없이 10초 대기 | 자동 로그아웃, 로그인 화면, 사유 표시 |
| 4 | 재로그인 후 5초마다 다른 메뉴 클릭 (총 15초 이상) | 로그인 유지 |
| 5 | 입력 중지 후 10초 대기 | 자동 로그아웃 |
| 6 | 재로그인 후 마우스만 움직이며 10초 대기 | 자동 로그아웃 |
| 7 | 관리자 계정 창 또는 비밀번호 변경 창을 열어 10초 대기 | 팝업과 관리자 화면 종료, 로그인 화면 |
| 8 | 재로그인, 다른 메뉴·팝업 입력 후 10초 이내 이동 | 타이머 갱신, 메뉴와 팝업 정상 동작 |
| 9 | 재로그인, 프로그램 닫고 다시 실행 | 이전 로그인 복원 안 함 |
| 10 | 직원용 RFID 프로그램 독립 실행 | 기존 출퇴근 정상 처리 |

실운영에서는 10초 설정을 제거하여 기본 15분을 사용합니다.

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
# 기존 직원용 설정 파일을 공유할 때:
python admin_gui.py --config .\cli_config.json
# 예: 30분
python admin_gui.py --config .\cli_config.json --idle-timeout-seconds 1800
```

## 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_idle_session.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -p "test_auth_service.py" -v
python -m unittest discover -s tests -p "test_password_hasher.py" -v
python -m unittest discover -s tests -v
```

마지막 전체 프로젝트 명령은 Windows 적용 후 종합 검증용입니다.
테스트는 운영 DB가 아닌 임시 DB를 사용합니다. 이번 작업 환경에서는 실제 그래픽 디스플레이가
없어 Tk 창 실행 테스트는 skip됩니다. Windows 데스크톱에서 --require-gui 및 위 수동 검증을 수행하세요.
전체 RFID/백업/복구 회귀 테스트는 이번 단계에서 다시 실행하지 않았습니다.

## Git commit

```powershell
git add app/models/auth.py app/services/auth_service.py app/services/admin_session_access.py app/gui/context.py app/gui/bootstrap.py app/gui/auth_controller.py app/gui/session_activity.py tests/test_admin_idle_session.py tests/test_admin_session.py STEP18_9_README.md
git commit -m "feat(auth): expire idle admin sessions and reset logout state"
```

## 이번 단계 실행 결과

| 테스트 | 실행 | 성공 | 실패/오류 | Skip |
| --- | ---: | ---: | ---: | ---: |
| 신규 STEP 18.9 전용 | 20 | 18 | 0 | 2 |
| 관리자 GUI 통합 (신규 전용 포함) | 448 | 368 | 0 | 80 |
| 기존 인증 Service | 26 | 26 | 0 | 0 |
| 비밀번호 해싱 | 24 | 24 | 0 | 0 |

자세한 로그는 STEP18_9_TEST_RESULTS.txt에 포함되어 있습니다.
