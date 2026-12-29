# STEP 18.11 — 관리자 인증 통합 테스트

## 적용 기준

STEP 18.10.1의 감사 로그 날짜 선택 달력 업데이트까지 적용한 프로젝트에 사용합니다. STEP 18.8.1(v2 최고 관리자 권한 및 논리 삭제), Windows GUI 수정, 18.9 세션 만료, 18.10 로그인 제한/감사 로그, 18.10.1 조회 기능을 모두 포함한 상태를 기준으로 합니다.

이번 변경은 **테스트 코드와 개발 문서만** 추가/수정합니다. 기존 인증 Service, Repository, GUI, DB 스키마(v2), 직원용 CLI/GUI, WAL, 운영 데이터는 변경하지 않습니다. 별도 패키지 또는 DB 마이그레이션이 필요하지 않습니다. 이 ZIP은 전체 프로젝트가 아니라 덮어쓰기용 증분 패치입니다.

## 변경 파일

- `tests/test_admin_auth_integration.py` (신규): 실제 v1/v2 임시 SQLite DB, 실제 비밀번호 해싱/검증, 인증/권한/감사 로그, Tkinter 통합 테스트.
- `tests/test_admin_audit_calendar.py` (수정): 날짜 입력칸의 읽기 전용 상태를 `ttk.Widget.instate(["readonly"])`로 검사. 일반 Tk 버튼 `cget("state")`는 `str()`로 정규화하여 Windows의 Tcl index 객체 반환 차이를 처리합니다. 미래 날짜 비활성화 검증은 그대로 유지합니다.
- `STEP18_11_README.md`, `STEP18_11_TEST_RESULTS.txt`, `STEP18_11_FROM_CALENDAR.patch`: 적용 안내, 실측 테스트 결과, 이전 단계 대비 코드 차이.

## 통합 시나리오 (신규 10개)

| 번호 | 분류 | 검증 내용 |
| --- | --- | --- |
| 1 | Service | 빈 DB 최초 회원가입, 필수값/비밀번호 확인, 최고 관리자 생성, 최초 가입 닫힘, 아이디 대소문자 중복, 해시 저장, 재시작 후 로그인/로그아웃 감사 연계 |
| 2 | Service | 연속 5회 실패에 따른 300초 잠금, 새로운 AuthService 인스턴스에도 잠금 유지, 정상 비밀번호도 잠금 중 거부, 만료 후 재로그인, 실패/잠금/차단/성공 로그 조회 및 비밀정보 비노출 |
| 3 | Service | 최고/일반 관리자 접근 권한, 최고 관리자 보호, 일반 관리자의 자신의 비밀번호 변경, 활성/비활성/논리 삭제, 비활성/삭제 계정 로그인 차단, 삭제된 아이디 재사용 금지, 과거 감사 기록 보존 |
| 4 | Service | 사용자 활동으로 유휴 시간 갱신, 조회만으로는 갱신 안 함, 유휴 만료, 만료 세션/이전 핸들 거부, 재로그인 및 수동 로그아웃/정상 종료 로그 |
| 5 | Service | 감사 로그 INSERT 실패 시 인증 처리 실패 및 실패 횟수 트랜잭션 롤백, 로그아웃 감사 저장 장애로도 세션은 종료, 경고 기록과 재로그인 |
| 6 | Service | 관리자 잠금 및 미로그인 상태에서도 실제 AttendanceService 출근/퇴근 처리 정상, 인증 감사 로그 및 제한 상태 유지 |
| 7 | Migration | v1 기존 계정/해시/감사 로그 보존, 백업 확인, v2 권한 지정, 기존 비활성 계정의 재활성화 및 로그인, 이전 세션 차단, 이전 로그 조회 |
| 8 | Tkinter | 최초 등록 폼/비밀번호 불일치, 실패/성공 로그인, 추가 계정/대소문자 중복, 감사 로그 목록/상세, 일반 관리자 메뉴/직접 접근 차단 |
| 9 | Tkinter | 계정 목록에서 비활성화/재활성화, 로그인 차단과 복구, 일반 관리자 비밀번호 변경 폼, 이전 비밀번호 차단/새 비밀번호 로그인 |
| 10 | Tkinter | 감사 로그 달력 팝업이 열린 상태의 세션 만료, 팝업/대시보드 닫힘, modal grab 해제, 로그인 복귀, 재로그인 후 이전 세션 콜백 무효 |

모든 새 DB는 `TemporaryDirectory` 내부에 자동으로 생성하고 테스트 후 정리합니다. 테스트에서 실제 운영 DB나 운영용 비밀번호를 사용하지 않습니다. 시간 경과는 테스트용 wall/monotonic clock으로 제어하므로 300초 또는 15분을 기다릴 필요가 없습니다. 일부 GUI 테스트는 실제 확인 다이얼로그의 확인 동작만 모킹하며 서비스/DB/위젯은 실제 사용합니다. 감사 로그의 비밀번호/해시/미확인 계정 원문 미노출, DB 무결성 및 참조 관계도 확인합니다.

## Windows 적용 및 검증 (PowerShell, 프로젝트 루트)

1. ZIP의 폴더 구조대로 프로젝트 루트에 압축을 풉니다. 기존 파일을 덮어쓸 때 `tests/test_admin_audit_calendar.py`만 수정됩니다. 이미 직접 수정한 테스트가 있다면 patch 및 차이를 확인하세요. `STEP18_11_FROM_CALENDAR.patch`는 검토용이며 ZIP 덮어쓰기와 중복 적용하지 않습니다.
2. 기존 달력 테스트 및 새 인증 통합 테스트를 실행합니다.

```powershell
python -m unittest discover -s tests -p "test_admin_audit_calendar.py" -v
python -m unittest discover -s tests -p "test_admin_auth_integration.py" -v
```

기대 개수: 달력 15개, 새 인증 통합 10개. 실제 Windows 데스크톱에서는 Tkinter 관련 SKIP 없이 통과해야 합니다.

3. 기존 관리자 GUI 전용 통합 테스트를 실행합니다. 기존 실행 스크립트가 새 `test_admin_*.py` 파일을 자동 탐색하므로 스크립트 변경은 없습니다.

```powershell
python -m scripts.run_admin_gui_tests --require-gui
```

4. 직원용 출퇴근 CLI/GUI, DB/백업/복구까지 전체 회귀 테스트를 실행합니다.

```powershell
python -m unittest discover -s tests -v
```

`--require-gui`는 기존 관리자 테스트 스크립트의 옵션이며 일반 unittest 옵션이 아닙니다. 실행 환경에 그래픽 디스플레이가 없으면 실제 Tkinter 테스트는 SKIP될 수 있습니다. GUI가 필요한 Windows 릴리스 검증은 이를 허용하지 않습니다.

## 수동 테스트 (운영 DB 사용 금지)

기존 `$testDb`가 관리자 테스트용 v2 DB를 가리키는지 먼저 확인합니다. 값이 비어 있거나 운영 DB를 가리키면 실행하지 않습니다.

```powershell
$testDb
Test-Path "$testDb"
python -c "import sys; from app.database.connection import get_connection; c=get_connection(sys.argv[1], read_only=True); print(c.execute('PRAGMA user_version').fetchone()[0]); c.close()" "$testDb"
python admin_gui.py --db "$testDb" --branch-code BR --idle-timeout-seconds 10
```

이미 관리자 계정이 등록된 DB라면 바로 로그인 창이 표시되는 것이 정상입니다. 빈 DB 최초 회원가입은 자동 테스트로 확인합니다. 수동 시험의 추가 계정 및 삭제 시험은 운영자가 사용하는 계정 대신 새 테스트 전용 아이디를 사용하세요. 10초 설정은 유휴 세션 검증용이며 실제 사용에서는 기본값 900초(15분)입니다.

| 테스트 | 기대 결과 |
| --- | --- |
| 최고 관리자 로그인 | 대시보드, 관리자 계정·감사 로그 접근 가능 |
| 일반 관리자 등록/중복 아이디 등록(대소문자 변형 포함) | 신규 등록만 성공, 동일 아이디 차단 |
| 일반 관리자 로그인 | 업무 화면과 자신의 비밀번호 변경 가능, 계정 관리/감사 로그 접근 차단 |
| 비활성 계정 로그인 | 차단; 최고 관리자가 재활성화하면 로그인 가능 |
| 테스트 일반 계정 논리 삭제 | 계정 명부에서 제외, 로그인 및 아이디 재사용 차단, 감사 로그 보존 |
| 최고 관리자 비활성화/삭제 요청 | 차단 |
| 자신의 비밀번호 변경 | 이전 인증 종료, 기존 비밀번호 차단, 새 비밀번호 로그인 |
| 잘못된 비밀번호 연속 5회 | 5분간 모든 로그인 제한, 재실행해도 잠금 유지; 만료 후 정상 로그인 (잠금 테스트는 다른 시험을 모두 마친 뒤 진행하는 편이 좋음) |
| 감사 로그 페이지 | 로그인 성공/실패/잠금/차단/로그아웃/세션 만료 조회, 상세 표시, 기간 선택 및 미래 날짜 비활성화 |
| 로그아웃 버튼 클릭 | 로그인 화면으로 복귀, LOGOUT 기록 |
| 달력 팝업/계정 관리 팝업이 열린 채 10초 미사용 | 자동 로그아웃, 팝업 닫힘, SESSION_EXPIRED 기록 |
| 재로그인 | 새 세션 정상 사용 |

수동 잠금·계정 논리 삭제는 테스트 DB의 상태를 바꿉니다. 테스트가 끝난 뒤 실제 운영 용도로 이 DB를 사용하지 마세요. 시험 중 실제 RFID 카드나 운영 DB를 통한 태깅은 필요하지 않습니다.

## 릴리스 판단

STEP 18.11 신규 테스트와 달력 테스트, `--require-gui`, 전체 프로젝트 회귀 테스트 및 Windows 수동 검증 통과 이후 STEP 18 완료로 판정합니다. 실제 운영 DB의 스키마 버전은 이번 패치에서 올리지 않습니다. 주의: 관리자 GUI 운영에는 앞서 적용한 STEP 18.8.1의 v2 스키마가 필요합니다. 변경 전 기존 운영 DB는 백업하고 기존 마이그레이션 절차를 별도로 검토해야 합니다.

## Git commit 제안

```powershell
git add tests/test_admin_auth_integration.py tests/test_admin_audit_calendar.py STEP18_11_README.md STEP18_11_TEST_RESULTS.txt STEP18_11_FROM_CALENDAR.patch
git commit -m "test(auth): verify administrator authentication lifecycle and audit integration"
```
