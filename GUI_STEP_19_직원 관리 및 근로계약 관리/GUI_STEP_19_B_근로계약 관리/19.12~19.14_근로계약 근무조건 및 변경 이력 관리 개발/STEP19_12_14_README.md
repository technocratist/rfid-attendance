# STEP 19.12–19.14 — 근무 유형, 소정근로조건, 근로계약 변경 및 갱신

## 적용 기준
STEP 19.10~19.11까지 적용된 프로젝트의 **증분 패치**입니다. 기존 프로젝트 루트에 ZIP의 폴더 구조 그대로 덮어쓰세요. 동봉 patch는 직접 수정한 파일과 비교하는 용도입니다. DB 파일, 테스트 직원, 비밀번호, EXE는 포함하지 않습니다. 추가 Python 패키지는 필요하지 않습니다.

**주의: STEP 19.12~19.14의 새 근무조건 입력·갱신 UI는 SQLite v5에서 활성화됩니다.** 기존 운영 DB 및 하드웨어 테스트 DB는 자동 변경되지 않습니다. v4 DB에서는 이전 시급·기간 화면을 계속 사용할 수 있습니다. 기존 v1~v4 RFID 데이터 읽기/기록 및 백업 호환성을 유지하되, 이전 EXE는 v5를 지원하지 않을 수 있으므로 운영 DB 마이그레이션 전에 현재 소스로 Windows 빌드하고 별도의 테스트 DB로 확인해야 합니다.

## 1. 개발 범위

|단계|주요 구현|
|---|---|
|19.12| 고정근무(FIXED)/변동근무(VARIABLE) 명시 선택, 고정근무의 반복 패턴 대상 속성, 기존 미확정 계약 표시 |
|19.13|주 소정근로시간·일수, 통상근로자 근무일수, 주 시작 요일·주휴일(선택), 균등 일별 근무시간·휴게시간 저장 및 순시간 산정 |
|19.14|신규 계약, 정보 정정, 적용일 기준 시급/근무조건 변경, 최신 계약 갱신, 이력 조회; 동일 트랜잭션에 감사 로그 기록 |

고정근무는 반복 패턴 적용 대상, 변동근무는 날짜별 일정 설정 대상으로 정합니다. 아직 실제 날짜별 근무 일정을 생성하지 않습니다. STEP 22에서 요일별 출퇴근 예정 시각, 요일별 휴게시간, 복수 일정과 대타 근무를 구현합니다. 일별 근무조건은 동일한 시간대로 근무하는 경우의 계약상 **균등 기준**입니다. 요일별 근무시간이 다르면 균등 기준 체크를 해제하고 주간 순근로시간 합계와 일수를 입력합니다. 실제 RFID 근무시간 및 실제 휴게시간을 변경하지 않습니다. STEP 24 주휴수당·인센티브 산정 및 최저시급 검증 또한 이번 범위에 포함하지 않습니다.

변동근무는 주 시간/일수가 모두 미정일 수 있습니다. 그 경우 미확정 표시, 후속 산정 보류용 속성 `weekly_conditions_ready=False`를 제공합니다. 기존 계약의 근무유형 값이 임시 VARIABLE일 수 있으므로 스키마 변환만으로 확인된 조건이라고 가정하지 않습니다. 시급은 기존 _krw 정책을 유지합니다(다국가 통화 설계는 별도 단계).

## 2. DB 변경 사항

기존 `employment_terms`의 기간, 시급, 근무유형, weekly_contract_seconds, weekly_contract_days 등은 그대로 유지합니다. v5에서 아래 세 컬럼만 추가합니다.

|컬럼|설명|
|---|---|
|daily_scheduled_seconds|균등 일별 근무시간(휴게 포함), 초 단위, 미지정 NULL|
|daily_break_seconds|균등 일별 예정 휴게시간, 초 단위, 미지정 NULL|
|conditions_confirmed|근무 유형 및 조건 입력 여부(0 미확정, 1 명시 선택); 기존 행은 0. 급여 확정 의미 아님.|

균등 모드에서는 `(일 근무시간 - 일 휴게시간) × 주 소정근로일수 = 주 소정근로시간`. 두 일별 컬럼은 함께 저장하거나 모두 NULL. 일 순근로시간은 저장된 두 값으로 계산합니다. 주간 시간·일수는 함께 지정하거나(고정 필수) 변동 시 모두 미지정 가능. 기존 DB의 주 0~144000초(40시간) 제약 유지; 명시된 주 시간은 양수. 이는 기존 **스키마 범위**이며 모든 법적/계약상 예외를 자동 판정하는 것이 아닙니다.

v5의 추가 INSERT/UPDATE 트리거로 일별/주별 값 일관성을 확인합니다. 기존에 저장되어 있던 근로계약 행을 수정하거나 삭제하지 않습니다. KST 날짜 기준, GUI의 마지막 날 포함 / DB의 effective_to 미포함 규칙 유지.

## 3. 테스트 DB만 마이그레이션

먼저 관리자 GUI, 직원용 GUI, CLI 및 자동 재실행·백업 프로세스를 **모두 종료**하십시오. ZIP을 적용한 후 기존에 쓰던 PowerShell `$testDb` 변수를 확인합니다.

```powershell
$testDb
Test-Path -LiteralPath "$testDb" -PathType Leaf
python -m scripts.migrate_employment_conditions --db "$testDb" --check
```

출력: `MIGRATION_CHECK_OK schema=4 terms=N (no migration)` 또는 이미 적용한 schema=5. 실패하면 적용하지 마세요. v1/v2/v3라면 이전 STEP의 공식 마이그레이션을 순서대로 적용해야 합니다.

```powershell
python -m scripts.migrate_employment_conditions --db "$testDb" --apply
```

출력: `MIGRATION_OK schema=5 terms=N` 및 `PRE_MIGRATION_BACKUP=...` (DB 옆에 독립 pre_v5 SQLite 백업). 한 트랜잭션에서 스키마 변경 및 무결성/외래키 검사. 실패하면 롤백. 백업이 생성되었다면 보존. 이미 v5이면 `ALREADY_MIGRATED`로 종료합니다. 운영용 attendance.db나 attendance_hardware_test.db는 위 명령에서 명시하지 않으므로 **변경하지 않습니다.**

```powershell
python -c "import sys,sqlite3; c=sqlite3.connect(sys.argv[1]); print(c.execute('PRAGMA user_version').fetchone()[0]); print(c.execute('PRAGMA integrity_check').fetchone()[0]); print(c.execute('PRAGMA foreign_key_check').fetchall()); c.close()" "$testDb"
```

기대: 5 / ok / []. DB를 삭제하거나 schema_v5.sql로 기존 DB를 덮어쓰지 마세요. schema_v5.sql은 신규 DB 정의입니다. 마이그레이션은 지정한 기존 DB만 대상으로 합니다.

## 4. GUI 수동 테스트

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

[직원 관리] → 직원 선택 → [근로계약 관리]로 이동합니다.

1. 기존 계약은 조건 미확정으로 표시됩니다. 기존 계약에 원래 합의된 조건을 보충할 때는 [정보 정정]을 사용합니다. 실질적인 변경이면 [조건 변경]을 사용합니다.
2. [신규 계약] → 시급·날짜·고정근무 선택 → 주 일수 3 → 균등 근무 체크 → 일 근무 05:30 및 휴게 00:30 입력: 주 순근로시간 15:00 자동 산정, 일 순근무 05:00. 저장 후 목록 및 상세 요약 확인.
3. 일별 근무시간이 다른 계약은 균등 체크 해제 후 주 순근로시간과 일수를 직접 입력합니다. 변동근무 유형에서는 둘 다 미지정 가능(산정 보류). 한쪽만 입력 시 거부됩니다.
4. 휴게시간이 총 근무시간 이상, 주 시간 40시간 초과, 잘못된 HH:MM, 날짜 중복, 퇴직일 이후 계약 등을 시도하여 검증합니다.
5. [조건 변경] → 기존 계약 범위 내 새로운 적용일, 시급 또는 근무 유형/시간/일수 수정 → 저장. 이전 조건의 종료일은 새 적용일 직전 날까지로 표시되며 새 계약은 기존 종료일까지 유지합니다.
6. [계약 갱신] → 가장 최근 계약 선택 → 새 시작일, 새 계약 마지막 날 또는 무기한, 시급 및 설정 조건 검토 → 저장. 이전 계약 종료일 이후 갱신하면 과거 계약 그대로 남습니다. 기간이 겹치면 이전 계약을 적용일 직전으로 종료하고 새 계약을 생성합니다. 이미 다른 미래 계약이 있는 경우 최신 계약 기준으로만 갱신할 수 있습니다. 기존 확정 급여에 영향을 주는 수정은 차단합니다.
7. [감사 로그] → 업무 유형 [근로계약 관리], 이벤트 [등록 (공통)]/[변경 (공통)] → 조회. 신규 등록, 정보 정정, 조건 변경, 갱신 및 이전 계약 종료의 변경 전후, 처리 관리자 및 시각, 작업 유형 사유 확인. 자유 입력 메모는 로그에 원문 노출하지 않습니다. 최고 관리자만 접근할 수 있습니다.
8. 일반 관리자도 직원/계약 관리 가능하나 감사 로그 화면은 접근할 수 없습니다. 로그아웃 및 세션 만료 시 계약 폼과 미저장 데이터 제거 확인.
9. 기존 RFID CLI 또는 직원용 GUI로 별도 **v5 테스트 DB**에서 출퇴근 및 자동 백업 확인. 운영용 기존 EXE는 v5 호환 확인 전 사용하지 마세요.

## 5. 자동 테스트 명령

```powershell
python -m unittest discover -s tests -p "test_admin_employment_conditions.py" -v
python -m unittest discover -s tests -p "test_admin_employment*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

동봉 테스트 결과에서 실제 실행한 범위 및 Skip을 확인하십시오. Windows Tk 실제 GUI 검증과 운영 EXE 빌드는 로컬에서 진행해야 합니다.

## 6. 커밋

```powershell
git add app scripts tests
git commit -m "feat(employment): manage work conditions and version contract renewals"
```

다음 단계: STEP 19.15 Treeview 기반 엑셀형 전체 직원 명부. 현재 유효한 계약 정보와 과거 이력을 연결하되 계약 미확정/부재/중복을 임의로 급여 계산에 사용하지 않습니다.
