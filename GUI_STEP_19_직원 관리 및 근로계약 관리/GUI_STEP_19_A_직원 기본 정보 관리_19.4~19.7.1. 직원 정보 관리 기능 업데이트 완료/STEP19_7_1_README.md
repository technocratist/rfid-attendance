# STEP 19.7.1 — 직원 정보 입력 및 삭제 기능 개선

## 적용 기준

STEP 19.4~19.7까지 적용·테스트를 완료한 프로젝트의 증분 패치입니다. ZIP의 폴더 구조대로 프로젝트 루트에 덮어쓰세요. 소스만 포함하며 기존 DB, 로그, 백업, EXE는 포함하지 않습니다. 직접 수정한 소스가 있는 경우 동봉 patch로 변경분을 검토하세요.

## 1. 변경 기능

- 전화번호: 010, 070, 080, 090으로 시작하는 정확히 11자리 ASCII 숫자 또는 3-4-4 하이픈 형식만 저장합니다. 예: `09012345678` → `090-1234-5678`. 미입력은 기존처럼 선택 사항입니다. 10자리, 12자리 이상, 중간 공백, 문자, 잘못된 하이픈, 국가번호 형식은 차단합니다. 번호의 실재 여부는 검사하지 않습니다.
- 직책: 직접 입력 대신 읽기 전용 Combobox로 아르바이트, 계약직, 정규직을 선택합니다. 신규 직책 값은 이 세 가지로 제한하고 직책 미입력은 기존처럼 허용합니다.
- 소속 지점: 인사정보 전용 읽기 전용 Combobox 및 직원 목록의 소속 지점 열을 추가합니다. 출퇴근 DB 지점(branch_id)은 기존대로 유지합니다. 한 작업 DB 지점에 등록된 직원의 HR 소속은 네 지점 중 선택 가능하며, 실제 RFID 어느 단말에서 찍을 수 있는지나 권한을 변경하지는 않습니다.
- 직원 삭제: 목록에서 직원 선택 → [직원 삭제] → 확인. 물리 삭제 대신 논리적 삭제(삭제 시각, 관리자, revision 기록 및 재직자는 비활성화)로 일반 직원 관리 목록과 전체 직원 수에서 제외합니다. 기존 근로계약, 출퇴근, 급여, 카드 이력은 보존됩니다. 삭제된 직원은 복구 화면 없이 수정·재등록(동일 DB 지점의 동일 사번)할 수 없습니다.
- 미종료 출퇴근 또는 유효 카드 할당이 남아 있으면 삭제 차단. STEP 20 카드 회수, STEP 23 근태 확정 등으로 먼저 처리해야 합니다. 기존 재직 상태 관리와 구분합니다.
- 직원 관리 권한이 있는 일반 관리자와 최고 관리자 모두 자신의 작업 DB 지점 직원 삭제 가능. 감사 로그 조회는 기존과 같은 최고 관리자 전용입니다.
- 신규 등록, 수정, 소속 지점 변경, 삭제의 감사 기록은 업무 데이터와 동일 트랜잭션에서 저장되며 개인정보(이름, 사번, 전화번호, 직책 원문)는 표시하지 않습니다. 삭제 이벤트는 UPDATE / 직원 삭제 / 직원 논리적 삭제로 기록됩니다.

| HR 소속 지점 코드 | 표시명 |
| --- | --- |
| SS_GN1 | 슈퍼스타코인 강남 1호점 |
| SS_GN2 | 슈퍼스타코인 강남 2호점 |
| BT_GN1 | 벌툰 강남 1호점 |
| BT_GN2 | 벌툰 강남 2호점 |

## 2. DB 스키마 v3 → v4

employees에 workplace_code, deleted_at, deleted_by와 조회 인덱스 및 삭제 상태 제약 트리거가 추가됩니다. 기존 branch_id, employee_id, 사번, 등록된 전화번호·직책, 출퇴근/급여/감사 이력은 바꾸지 않습니다. 기존 소속 지점은 미지정(NULL)으로 보존되며 관리자 수정으로 명시적으로 선택해야 합니다. 기존 자유 입력 직책을 임의로 변경하지 않습니다. 기존에 저장된 잘못된 전화번호는 자동으로 변경하지 않으며 편집 저장 시 올바른 형식으로 수정하거나 비울 수 있습니다.

프로그램은 자동으로 DB 스키마를 변경하지 않습니다. 이번 테스트는 기존 관리자 테스트 DB(스키마 v3)에만 적용하세요. v1/v2라면 STEP 18.8.1 및 STEP 19.1의 마이그레이션을 먼저 순서대로 적용해야 합니다.

### 적용 순서 (PowerShell)

1. CLI, 직원용 GUI, 관리자 GUI 및 자동 재실행/백업 프로세스를 종료한 상태인지 확인.
2. ZIP 덮어쓰기. 기존 PowerShell의 `$testDb`가 실제 관리자 테스트 DB 파일을 가리키는지 확인.

```powershell
$testDb
Test-Path -LiteralPath "$testDb" -PathType Leaf
python -m scripts.migrate_employee_profiles --db "$testDb" --check
```

정상: `MIGRATION_CHECK_OK schema=3 employees=N (no migration)`. 이미 v4인 경우 schema=4 표시 가능. check 실패하거나 파일이 올바르지 않으면 apply 하지 마세요.

3. 테스트 DB만 변환.

```powershell
python -m scripts.migrate_employee_profiles --db "$testDb" --apply
```

정상: `MIGRATION_OK schema=4 employees=N`, `PRE_MIGRATION_BACKUP=...` 표시. DB 옆에 pre_v4 백업 생성 후 하나의 트랜잭션에서 스키마 변경·무결성 검증. 실패 시 롤백하고 백업은 보존합니다. 중복 실행 시 `ALREADY_MIGRATED schema=4`로 종료합니다.

4. 버전 및 무결성 확인.

```powershell
python -c "import sys,sqlite3; c=sqlite3.connect(sys.argv[1]); print(c.execute('PRAGMA user_version').fetchone()[0]); print(c.execute('PRAGMA integrity_check').fetchone()[0]); print(c.execute('PRAGMA foreign_key_check').fetchall()); c.close()" "$testDb"
```

기대값: 4, ok, [].

5. 관리자 실행.

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

기존 운영 DB `data/attendance.db`, 하드웨어 DB `data/attendance_hardware_test.db`는 위 명령으로 변경하지 않습니다. 업데이트된 Python 코드의 출퇴근 엔진은 v1~v4를 인식하지만 배포된 이전 EXE는 v4를 인식하지 못할 수 있습니다. 운영 DB를 이전하기 전에 출퇴근 프로그램을 새 소스로 다시 빌드하고 별도 호환성/백업/복구 테스트를 진행하세요. v3 이하에서는 기존 관리자 기능은 유지되지만 업데이트된 직원 관리 화면은 v4 적용을 요구합니다. `app/database/schema_v4.sql`은 새 빈 DB용이며 기존 DB에 실행하지 않습니다.

## 3. 수동 테스트

| 항목 | 기대 결과 |
| --- | --- |
| 01000000000000 등록 | 저장 차단 |
| 01012345678, 07012345678, 08012345678, 09012345678 | 각각 3-4-4 형식으로 저장 |
| 010-1234-5678 | 정상 저장 |
| 010-000-0000, 02012345678, 010 1234 5678 | 저장 차단 |
| 직책 드롭다운 | 아르바이트·계약직·정규직 선택, 임의 값 입력 불가 |
| 소속 지점 드롭다운 | 네 지점 표시, 변경 후 조회 시 반영, RFID branch_id 불변 |
| 직원 삭제 확인 취소 | 그대로 유지 |
| 미종료 근무/카드 할당 없는 직원 삭제 | 목록 및 현재 전체 직원 수에서 제외, DB 기록 보존 |
| 삭제된 사번 다시 등록 | 중복 차단 |
| 열린 근무/유효 카드 할당 있는 직원 삭제 | 차단 |
| 최고 관리자 감사 로그 → 직원 관리 → 변경 | 삭제 이벤트·수행자·시각 및 안전한 변경 정보 확인 |
| 일반 관리자 | 직원 관리 가능, 감사 로그 조회 불가 |
| 기존 RFID | 정상 출근·퇴근, 비활성 직원 출근 차단, 기존 기록 보존 |

## 4. 자동 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_employee_profiles.py" -v
python -m unittest discover -s tests -p "test_admin_employee_gui.py" -v
python -m unittest discover -s tests -p "test_admin_employee_management.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

Linux 개발 환경에서 신규 전용 테스트 12개 성공. 관련 회귀 테스트(신규 테스트 포함) 246개 중 221 성공, 25 Skip, 실패·오류 0개. 실제 Windows/Tkinter/하드웨어, 전체 회귀 스위트는 이번 단계에서 검증하지 않았습니다. 테스트 상세는 STEP19_7_1_TEST_RESULTS.txt 참고.

## 5. Git commit

```powershell
git commit -m "feat(employees): validate phone numbers, add workplace and position selectors, and soft-delete employees"
```
