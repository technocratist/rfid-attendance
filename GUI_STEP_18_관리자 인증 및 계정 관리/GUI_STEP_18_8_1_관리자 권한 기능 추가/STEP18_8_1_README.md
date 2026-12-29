# STEP 18.8.1 — 최고 관리자, 관리자 계정 권한 및 논리적 삭제

## 적용 전 주의 사항

기존 STEP 18.8 또는 18.9 프로젝트를 대상으로 한 변경 파일 패치입니다. STEP 18.9의
세션 만료 소스 중 필요한 파일도 함께 포함했습니다. 기존 운영 DB/설정 파일은 ZIP에
포함되지 않으며 자동 수정하지 않습니다. 기존 코드가 사용자 PC에서 추가로 수정된
경우에는 Git 변경 내역과 동봉한 FROM_STEP18_9.patch를 비교해 필요한 변경만 병합하세요.
18.8에서 사용자가 직접 수정한 소스의 현재 내용은 확인할 수 없었습니다.

**운영 DB는 v1 -> v2로 명시적 마이그레이션합니다.** 운영/테스트 DB를 구분하세요.
기존 파일에 `schema_v2.sql`을 직접 실행하거나 DB를 초기화하면 안 됩니다.

기존 직원용 EXE는 v1만 허용하므로 v2 DB로 전환하기 전에 새 코드를 적용한 상태에서
Windows EXE 재빌드·배포가 필요합니다. 새 직원용 CLI/GUI 소스 및 EXE는 v1/v2 모두
지원하도록 업데이트했습니다. 구버전 관리자 GUI로의 권한 우회를 피하려면 구버전 코드를
운영용으로 사용하지 마세요. 새 관리자 GUI 실행 진입점은 v2만 허용합니다.
기존 단위 테스트/유지보수용 Python AuthService API는 v1 동작을 호환용으로 유지합니다.
신규 비GUI 서비스에는 AuthService(..., require_role_schema=True)를 사용하세요.

## 1. DB 스키마

- app/database/schema_v1.sql: 기존 버전 보존 (기존 직원용 EXE 자원/기존 테스트).
- app/database/schema_v2.sql: **새 빈 DB 전용** 전체 스키마.
- app/database/admin_roles_schema.py: 기존 v1 DB에 추가할 DDL.
- app/database/admin_roles_migration.py: 선택한 활성 계정의 최고 관리자 지정, 백업,
  감사 로그, 단일 트랜잭션, 무결성 검사.
- scripts/migrate_admin_roles.py: 읽기 전용 검사와 실제 적용 명령.

admin_users 추가 컬럼:
- role TEXT NOT NULL DEFAULT 'ADMIN', CHECK SUPER_ADMIN/ADMIN
- deleted_at INTEGER NULL (UTC Unix seconds)
- deleted_by TEXT NULL REFERENCES admin_users(admin_id)

최고 관리자 1명 제한은 부분 UNIQUE INDEX + INSERT/UPDATE 트리거로 시행합니다.
최고 관리자는 비활성화/삭제/역할 변경 불가, 일반 관리자 존속 시 신규 최고 관리자
생성 불가, 물리적 삭제 차단, 삭제 후 일반 계정 복구 및 동일 아이디 재사용 차단입니다.
단, SQLite 파일 및 코드에 직접 접근할 수 있는 OS 운영자 권한을 막는 보안 경계는 아닙니다.
운영 PC에는 DB, 백업, 프로젝트 파일 접근 권한을 별도 관리해야 합니다.

최고 관리자 범위는 **SQLite DB 하나당 1명**입니다. 멀티 지점 웹 백엔드의 전사
권한은 향후 중앙 서버 연동 시 별도 설계합니다.

## 2. 테스트 DB 마이그레이션

프로젝트 루트, 기존 venv PowerShell에서 실행합니다. 우선 테스트 DB로만 검증합니다.
기존 STEP 18에서 사용한 `$testDb` 변수가 존재해야 합니다. 없으면 실제 테스트 DB 전체 경로를
직접 할당합니다. `BR`은 기존 테스트 지점 코드입니다.

기존 계정 중 최고 관리자로 지정할 실제 아이디를 입력합니다. 기존 비밀번호를 알고 있고
활성 상태인지 먼저 확인하세요. 여러 계정이 존재할 경우 가장 오래된 계정을 임의 지정하지 않습니다.

```powershell
$superAdmin = Read-Host "admin"
python -m scripts.migrate_admin_roles --db "$testDb" --super-admin "$superAdmin" --branch-code BR --check
```

`MIGRATION_CHECK_OK schema=1 administrators=N (no migration)`이면 읽기 검사 통과입니다.
이 단계는 DB 스키마를 변경하지 않습니다.

직원용 GUI/CLI, 관리자 GUI, 백업/복구 도구를 종료하고 자동 실행을 잠시 비활성화합니다.
태그 처리 중에는 종료하지 말고, 미해결 복구 저널(IN_FLIGHT)이 있으면 기존 복구 절차부터 완료합니다.

```powershell
python -m scripts.migrate_admin_roles --db "$testDb" --super-admin "$superAdmin" --branch-code BR --apply
```

성공 시:
```text
MIGRATION_OK schema=2 administrators=N
PRE_MIGRATION_BACKUP=...pre_v2_<timestamp>_<id>.db
```

- 원본 DB와 별도로 **독립적인 v1 SQLite 백업**을 자동 생성합니다.
- 선택된 관리자 ID, 기존 직원·근태·감사 이력, 모든 비밀번호 해시와 활성 상태를 보존합니다.
- 기존 최고 관리자 지정은 SYSTEM 감사 로그(UPDATE) 1건 기록합니다.
- 백업 실패, DDL 실패, 무결성 오류 시 변경을 진행하지 않거나 트랜잭션을 롤백합니다.
- 실패 시 이미 생성된 백업은 보존됩니다. 원본 옆 pre_v2 파일을 확인하세요.
- 이미 완료된 DB에 같은 계정으로 다시 실행하면 ALREADY_MIGRATED이며, 다른 최고 관리자로
  재지정하지 않습니다.
- 최초 관리자 테이블이 완전히 비어 있는 DB는 `--super-admin`을 제외하고 실행합니다.
  v2 최초 회원가입에서 최고 관리자 1명을 생성합니다.
- 기존 계정 중 활성·지원 해시 계정이 없다면 마이그레이션을 중단합니다. 임의 재활성화하지 않습니다.

검증용 DB 조회(비밀번호 해시 출력 없음):

```powershell
python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print('schema:',c.execute('PRAGMA user_version').fetchone()[0]); print(c.execute('SELECT username,role,is_active,deleted_at FROM admin_users ORDER BY username').fetchall()); print('FK:',c.execute('PRAGMA foreign_key_check').fetchall()); c.close()" "$testDb"
```

기대: schema 2, SUPER_ADMIN 정확히 1명(계정 테이블이 비어 있으면 0명),
나머지는 ADMIN, FK [].

## 3. 운영 DB 적용 (테스트 완료 후에만)

1. 현재 운영 설정 파일의 정확한 DB 경로 및 지점 코드 확인.
2. Windows 자동 실행 중지, 직원용 GUI/CLI와 관리자 GUI의 정상 종료 확인.
3. 기존 STEP 14 방식의 정상 백업도 별도로 권장. 원시 WAL 파일 복사/삭제 금지.
4. 최신 소스 반영 후 사용 중인 직원용 EXE의 새 배포본 빌드. 기존 배포본은 별도 보존.
5. 운영 DB 대상으로 --check, 이후 --apply. 반드시 실제 등록된 최고 관리자 아이디 선택.
6. 신규 EXE의 --check 및 새 관리자 GUI 로그인 검증. 직원 카드 출근·퇴근 테스트 완료.
7. 정상 검증 후 해당 GUI 자동 실행 다시 활성화.

운영 경로를 입력하는 예:
```powershell
$prodDb = Read-Host "운영 attendance.db 전체 경로"
$branch = Read-Host "운영 지점 코드"
$superAdmin = Read-Host "최고 관리자로 지정할 기존 아이디"
python -m scripts.migrate_admin_roles --db "$prodDb" --super-admin "$superAdmin" --branch-code "$branch" --check
python -m scripts.migrate_admin_roles --db "$prodDb" --super-admin "$superAdmin" --branch-code "$branch" --apply
```

실제 직원용 GUI EXE 운영의 경우 기존 STEP 16.3.8의 스크립트를 이용합니다.
현재 GUI 자동 실행이 등록되어 있는 경우에만:
```powershell
.\windows\manage_gui_exe.ps1 -Action Disable
# 직원용 GUI/관리자 GUI를 정상 종료하고 모든 관련 프로그램 종료를 확인
# 기존 gui_dist를 충돌하지 않는 다른 위치에 보존한 후 빌드
Move-Item -LiteralPath .\gui_dist -Destination (".\gui_dist_v1_" + (Get-Date -Format yyyyMMdd_HHmmss))
.\windows\build_gui.ps1
```

(운영 CLI EXE 사용 중이라면 동일 원칙으로 manage_cli_exe.ps1 및 build_cli.ps1 사용.)
기존 프로그램 버전/경로는 위의 예시와 실제 운영 환경을 우선합니다.

마이그레이션 및 빌드 완료 후:
```powershell
$check = Start-Process -FilePath ".\gui_dist\attendance_gui.exe" -ArgumentList '--check --config .\cli_config.json' -Wait -PassThru
$check.ExitCode
```
ExitCode 0 확인. 실제 직원용 GUI와 관리자 GUI에서 동작 확인 후:
```powershell
.\windows\manage_gui_exe.ps1 -Action Enable
.\windows\manage_gui_exe.ps1 -Action Start -ConfirmReady
```
이 작업은 등록된 기존 자동 실행 작업에만 적용합니다.

롤백: DB 전환 즉시 실패했다면 모든 프로세스를 종료한 채 pre_v2 백업을
**새 .db 파일**로 복원하고 운영 설정이 그 파일을 사용하도록 검토합니다.
새 v2 DB에 실제 출퇴근/관리 작업을 시작한 이후에는 v1 백업으로 되돌리면
전환 후 입력된 데이터가 유실되므로 임의 롤백하지 마세요. 원본 및 모든 백업 보존.
일반적인 새 v2 스냅샷은 STEP 14 복구 도구로 검증/복구 가능합니다.

## 4. 기능 검증

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

| 검증 | 기대 결과 |
|---|---|
| 최고 관리자 로그인 | 관리자 계정 버튼 표시, 상태 표시줄 최고 관리자 표시 |
| 일반 관리자 등록 | ADMIN으로만 등록 |
| 최고 관리자 계정 선택 | 비활성화·삭제 버튼 비활성 |
| 일반 관리자 비활성화/활성화 | 정상 처리, 비활성 로그인 거부 |
| 일반 관리자 삭제 | 확인 후 목록 즉시 제외 |
| 삭제 계정으로 로그인 | 실패 |
| 삭제된 아이디 재등록 | 중복으로 실패 |
| 일반 관리자로 로그인 | 관리자 계정 버튼 없음; 일반 업무 화면 정상 |
| 일반 관리자 비밀번호 변경 | 본인 변경 가능 |
| 다른 프로세스에 로그인된 일반 관리자 삭제 | 현재 보호된 작업/세션 상태 조회에서 무효화 |
| STEP 18.9 로그아웃·자동 만료 | 15분 기본값 유지; --idle-timeout-seconds 10으로 시험 |
| 직원용 RFID 출근/퇴근 | 정상 기록; 기존 할당/근태/감사 FK 보존 |
| v2 백업 및 새 파일 복구 | manifest schema_version=2, 정상 검사/복구 |

새 v2와 기존 v1 백업을 함께 조회할 수 있습니다. v1 백업 복구본으로 신버전 관리자 GUI를
실행하려면 다시 v2 마이그레이션해야 합니다.

## 5. 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_roles_v2.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -p "test_backup.py" -v
python -m unittest discover -s tests -p "test_windows_autostart.py" -v
python -m unittest discover -s tests -p "test_employee_operations.py" -v
python -m unittest discover -s tests -p "test_cli_recovery.py" -v
python -m unittest discover -s tests -v
```

이번 개발 환경은 Windows가 아니며 actual USB RFID / Windows EXE 빌드 / 실제 Tk 디스플레이를
검증할 수 없습니다. 전체 프로젝트 테스트도 실행하지 않았습니다(Rich 미설치).
테스트 DB는 임시 디렉터리를 사용하고 운영 DB는 접근/변경하지 않았습니다.

## 6. 권장 Git commit

```powershell
git diff
git status
# 테스트/확인한 변경 파일만 스테이징 (운영 .db 및 백업 파일은 제외)
git commit -m "feat(auth): migrate schema v2 and enforce single super-admin permissions"
```

## 7. 이번 작업의 테스트 결과

| 테스트 | 실행 | 통과 | 실패/오류 | Skip |
| --- | ---: | ---: | ---: | ---: |
| 신규 v2 전용 | 19 | 18 | 0 | 1 |
| 관리자 GUI 통합(신규 포함) | 467 | 386 | 0 | 81 |
| 백업/복구 | 33 | 33 | 0 | 0 |
| 자동 실행 | 18 | 18 | 0 | 0 |
| 직원 GUI 운영 | 21 | 21 | 0 | 0 |
| CLI 장애 복구 | 27 | 27 | 0 | 0 |
| 기존 인증 Service | 26 | 26 | 0 | 0 |
| 비밀번호 해싱 | 24 | 24 | 0 | 0 |
| 출퇴근 처리 | 32 | 32 | 0 | 0 |
| 직원 GUI 장애 복구 | 15 | 15 | 0 | 0 |
| 기존 감사 로그 | 23 | 23 | 0 | 0 |

신규 v2 전용 테스트는 실제 임시 DB에서 마이그레이션·계정 삭제·실제 Service
출퇴근 기록·v2 스냅샷 복구까지 검증했습니다. Windows 실제 GUI, EXE 빌드,
RFID 하드웨어 검증은 대상 PC에서 추가 확인하셔야 합니다.
기존 관리자 Repository 공개 모델 테스트의 기대 필드 목록에 새 role/deleted_at/deleted_by를
반영했습니다. 기존 테스트의 비밀번호 비노출 검증은 유지했습니다.
초기 관리자 회귀 실행에서 공개 모델 필드 비교 1건이 실패했으나 기대값 수정 후 재실행하여
467개 모두 성공 또는 GUI 환경 Skip으로 마무리했습니다.
