# STEP 18.6 — 관리자 로그인 세션 관리 및 화면 접근 제어

## 1. 적용 방법

STEP 18.5까지 반영한 프로젝트 루트에 ZIP의 디렉터리 구조 그대로 덮어씁니다.
이번 패치는 변경된 소스 및 테스트 파일만 포함합니다.
기존 `attendance.db`, 외부 DB 설정, 관리자 계정 및 기존 출퇴근 데이터를 변경/삭제하지 않습니다.
DB 마이그레이션과 외부 패키지 설치는 필요하지 않습니다.

## 2. 변경 범위

| 변경 파일 | 역할 |
| --- | --- |
| app/models/auth.py | 불변 세션에 관리자 아이디와 로그인 시각 추가 |
| app/services/auth_service.py | 발급 객체 동일성 검증, 활성 계정·사용자 정보·지점·비밀번호 해시 검증, DB 실패 시 세션 폐기, 보호 쓰기 트랜잭션 내 동일 세션 재검증 |
| app/services/admin_session_access.py | 특정 로그인에 묶인 인증/관리 기능 접근 컨텍스트 |
| app/gui/auth_controller.py | 로그인/로그아웃 화면 제어, 5초 주기 재검증, 타이머/팝업 폐기, 이전 세션 콜백 차단 |
| app/gui/application.py | 화면 생성·이동·재조회·비밀번호 변경 진입 제어, 세션 무효 시 화면 즉시 숨김 및 로그인 복귀, 상태 표시줄 관리자 식별 |
| app/services/dashboard_service.py | 조회 시작 및 끝의 세션 검증. 세션이 바뀌면 조회 결과 반환 금지 |
| app/gui/pages/system.py | 인증 실패 시 기존 표시 값 및 스냅샷 제거 |
| tests/test_admin_session.py | 세션 및 보호 기능 신규 테스트 |
| tests/test_admin_dashboard.py | 조회 전후 이중 검증에 맞춘 기존 테스트 업데이트 |
| tests/test_admin_system_status.py | 인증된 시스템 조회의 테스트 fixture 업데이트 |
| tests/test_admin_integration.py | 실제 DB 스키마 불일치 시 화면 재조회 단계부터 즉시 차단하도록 기대값 업데이트 |

## 3. 사용자 동작

1. 로그인에 성공하면 프로세스 메모리에 고유한 세션 객체를 생성합니다.
   세션에는 관리자 내부 ID, 로그인 아이디, 이름, 지점 ID, 로그인 시각(Unix 초)이 있습니다.
   비밀번호와 비밀번호 해시는 공개 세션 모델에 포함하지 않습니다.
2. 관리자 GUI 하단에 `관리자: 이름 (아이디)`가 표시됩니다.
   UI에서 길이가 긴 이름/아이디는 축약 표기하고 실제 세션 값은 그대로 보존합니다.
3. 메뉴 이동, 페이지 생성/재진입, 대시보드/시스템 상태 재조회,
   기존 비밀번호 변경 기능에 진입할 때 인증을 다시 확인합니다.
4. 로그인 중 약 5초마다 읽기 전용 연결로 계정 상태를 재확인합니다.
   관리자 계정의 삭제/비활성화, 이름/아이디/비밀번호 변경, 유효하지 않은 지점,
   DB 인증 접근 오류가 확인되면 세션을 폐기하고 로그인 화면으로 복귀합니다.
   DB 장애로 로그인 준비 상태를 확인할 수 없는 경우 로그인도 제한되며
   장애 조치 후 프로그램을 다시 실행해야 합니다.
5. 정상 로그아웃 또는 프로그램 종료 시 세션, 관리자 화면, 다이얼로그, 재검증 타이머가 정리됩니다.
   새 로그인은 이전과 같은 관리자라도 별도 세션 객체이며, 기존 콜백은 재사용할 수 없습니다.

5초는 Tk 이벤트 루프에 예약하는 재검증 간격이지 엄격한 실시간 보장이나 유휴 만료 시간이 아닙니다.
동기 DB 읽기/잠금, 이벤트 루프 장시간 작업 시 지연될 수 있습니다. 세션 검증은 비밀번호 KDF를
매번 반복하지 않습니다. 유휴 세션 만료/자동 로그아웃 정책은 STEP 18.9, 신규 감사 로그 항목은
STEP 18.10에서 개발합니다. 기존 비밀번호 수정 및 계정 등록 감사 로그는 유지합니다.

## 4. 이후 STEP 19~26 관리 기능 연결

기존의 Repository는 SQL 저장/조회 담당이며 자체적으로 인증 주체를 생성하지 않습니다.
실제 관리 기능의 Service가 인증을 확인하고 같은 작업 트랜잭션 안에서 권한을 재확인하도록 설계합니다.
GUI에서는 사용자 입력으로 관리자 ID 또는 지점을 신뢰하지 않습니다.

예시 — 이미 인증된 관리자 화면에서:

```python
access = application.session_access
session = access.require_session()
actor_id = session.admin_id
branch_id = session.branch_id
# 보호된 Service 메서드에 access를 전달하고 Service의 실제 트랜잭션에서도 확인.
```

`AdminSessionAccess`는 특정 로그인에 결합된 내부 Python 객체이며 네트워크 인증 토큰이 아닙니다.
AuthService/GUI는 기존처럼 Tk 이벤트 루프의 단일 스레드에서 사용합니다.
placeholder 화면에 아직 존재하지 않는 직원/카드/급여 관리 Service는 후속 단계에서 위 방식으로 연결해야 합니다.
독립 운영 진단용 SystemStatusService 자체는 비관리자 진단에도 사용할 수 있으나,
관리자 GUI에서의 조회는 세션 보호 경로를 통과합니다.
샘플 데이터 전용 미리보기와 직원용 RFID CLI/GUI는 로그인 대상이 아닙니다.

이 인증은 관리자 애플리케이션의 진입/관리 기능 접근 제어입니다.
운영 PC에서 직접 SQLite 파일이나 Python 소스를 수정할 권한을 가진 OS 사용자까지
차단하는 보안 경계는 아니므로 Windows 계정/파일 접근 권한도 별도로 관리해야 합니다.

## 5. 테스트 명령 (Windows PowerShell, 프로젝트 루트, 기존 가상환경)

STEP 18.6 단일 테스트:

```powershell
python -m unittest discover -s tests -p "test_admin_session.py" -v
```

관리자 GUI 관련 통합 테스트 (Windows GUI 필요, skip도 실패로 처리):

```powershell
python -m scripts.run_admin_gui_tests --require-gui
```

기존 인증과 해싱 회귀 테스트:

```powershell
python -m unittest discover -s tests -p "test_auth_service.py" -v
python -m unittest discover -s tests -p "test_password_hasher.py" -v
```

전체 출퇴근 프로젝트 회귀 테스트 (사용자 Windows에서 실행 권장):

```powershell
python -m unittest discover -s tests -v
```

실제 GUI 수동 확인은 운영 DB가 아닌 기존 STEP 18.4~18.5 테스트 DB에서 진행합니다.
`$testDb`는 기존에 생성하여 관리자 계정을 등록한 테스트 DB의 실제 경로입니다.

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

| 테스트 | 기대 결과 |
| --- | --- |
| 실행 후 로그인 전 | 관리자 메뉴, 대시보드 미노출 |
| 올바른 관리자 로그인 | 대시보드 이동, 상태 표시줄에 이름/아이디 표시 |
| 메뉴 이동 및 새로고침 | 정상 조회 |
| 로그아웃 | 관리자 화면 제거, 로그인 화면 복귀 |
| 다시 로그인 | 이전 화면의 상태나 세션을 재사용하지 않음 |
| 별도 관리자 GUI에서 같은 테스트 계정의 비밀번호를 변경 | 기존 GUI는 다음 검증 시 로그인 화면으로 복귀 (버튼 클릭 시 즉시 검증, 유휴 상태라면 보통 약 5초) |
| 로그인 후 창 종료 및 재실행 | 로그인부터 다시 시작 |

마지막에서 두 번째 시나리오는 비밀번호가 변경됩니다. 반드시 전용 테스트 DB에서만 진행하십시오.

## 6. 권장 커밋

```text
feat(auth): bind admin sessions and enforce protected screen access
```
