# STEP 19.20 직원 등록 및 근로계약 통합 테스트

## 적용 기준

- STEP 19.16~19.19까지 적용된 프로젝트, SQLite schema v7.
- ZIP 파일을 프로젝트 루트에 기존 폴더 구조대로 추가합니다.
- 업무 기능 구현 파일의 변경 또는 DB 마이그레이션은 없습니다.
- 운영 DB와 개발 DB는 테스트에서 접근하지 않습니다. 테스트가 자체 임시 DB를 만들고 정리합니다.
- 테스트용 계정 및 직원 정보는 모두 가상 데이터입니다.
- 실제 RFID 장치 대신 기존 AttendanceService에 가상 HID 입력을 전달합니다.
- 실제 GUI 테스트는 Tk 디스플레이가 필요합니다.

## 변경 파일

`tests/test_admin_employee_contract_integration.py` (신규)
`STEP19_20_README.md` (신규)
`STEP19_20_TEST_RESULTS.txt` (신규)

## 통합 시나리오

| 테스트 | 검증 범위 |
| --- | --- |
| registration_edit_status_contract_history_roster_and_audit | 직원 등록 및 전화번호 정규화, 일반 관리자 수정, 휴직/복직, 고정근무 계약 정정, 변동근무 전환, 갱신, 날짜 경계의 적용 계약, 검색/필터/정렬, 감사 로그의 담당자 및 개인정보 마스킹 |
| failed_input_stale_versions_and_overlapping_contracts_do_not_write | 사번 중복, 잘못된 전화번호, 오래된 수정 버전, 중첩 계약 거절 및 무변경 |
| renewal_failure_rolls_back_old_contract_new_shifts_and_audit | 임시 트리거로 갱신 감사 로그 저장 실패 주입, 이전 계약 종료/신규 계약/변동근무 일정/감사 로그의 원자적 롤백, 이후 재시도 |
| open_rfid_guard_status_delete_and_historical_preservation | OPEN 근무 중 휴직·삭제 금지, RFID 퇴근, 휴직 중 태그 차단, 카드 회수 후 퇴직·논리 삭제, 사번 재사용 차단, 과거 출퇴근·계약 보존 |
| general_admin_isolation_and_session_expiry | 일반 관리자 계약 조회 가능·감사 로그 불가, 지점 간 직원 및 계약 접근 차단, 세션 만료 후 DB 변경 금지 |
| backup_restore_preserves_v7_employee_contract_and_audit_snapshot | v7 백업과 별도 파일 복구, 직원/근로계약/변동 일정/감사 로그 비교, integrity_check 및 foreign_key_check |
| form_save_to_roster_and_contract_audit_workflow | Tcl 변수와 위젯 대역을 이용한 실제 직원·계약 저장 핸들러, 저장 취소, 갱신, 명부 조회/복합 필터/정렬 및 서비스 감사 로그 연결 |
| new_employee_through_contract_renewal_detail_and_audit_gui | 실제 Tk GUI에서 신규 직원 등록→상세→계약 등록→갱신→정보 수정→감사 로그 조회→명부 복귀→검색/정렬→휴직 |
| general_admin_can_edit_but_cannot_open_audit_and_expiration_clears | 실제 Tk GUI 일반 관리자 편집, 감사 로그 메뉴 제한, 세션 만료 후 로그인 복귀 및 화면 데이터 초기화 |

실제 Tk 화면 테스트는 디스플레이가 없으면 skip됩니다. 모든 Windows 화면 테스트 및 수동 확인 후 STEP 19를 종료하세요.

## 실행 (프로젝트 루트, PowerShell)

개별 테스트:

```powershell
python -m unittest discover -s tests -p "test_admin_employee_contract_integration.py" -v
```

관리자 GUI 관련 전체 테스트 (Tkinter 화면이 실행 가능한 Windows에서):

```powershell
python -m scripts.run_admin_gui_tests --require-gui
```

전체 프로젝트 회귀 테스트:

```powershell
python -m unittest discover -s tests -v
```

Rich 패키지가 없는 경우 기존 사용자 환경과 동일한 의존성을 설치합니다.

```powershell
python -m pip install -r requirements-step16.1.txt
```

## 수동 검증

기존 개발 DB를 유지합니다. 수동 테스트로 변경한 개발 DB의 직원, 계약, 감사 로그가 실제로 저장되므로 가상 직원만 사용합니다. 필요하면 개발 DB를 기존 백업 기능으로 백업하세요. 운영 DB는 사용하지 마세요.

```powershell
Test-Path -LiteralPath "data/attendance_dev_test.db" -PathType Leaf
python -c "from contextlib import closing; from app.database.connection import get_connection; c=get_connection('data/attendance_dev_test.db',read_only=True); print('개발 DB schema:',c.execute('PRAGMA user_version').fetchone()[0]); c.close()"
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

| 번호 | 수동 테스트 | 기대 결과 |
| --- | --- | --- |
| 1 | 최고 관리자 로그인, 직원 신규 등록 (미사용 사번, 숫자 전화번호) | 명부 자동 선택, 전화번호 하이픈 형식 |
| 2 | 14자리 전화번호 또는 중복 사번으로 등록 시도 | 저장 차단 |
| 3 | 직원 이름, 직책, 소속 지점 수정 | 명부 및 상세 화면 갱신 |
| 4 | 고정근무 신규 계약: 월·화·수 10:00~17:00, 휴게 13:00~13:30, 시급 12,000원 | 일 순근로 06:30, 주 순근로 19:30, 3일, 요일 표시 |
| 5 | 기존 계약 정보 정정, 적용 기간 내 조건 변경 | 정정 반영, 조건 변경 시 이전 계약 기간 분리 및 감사 로그 |
| 6 | 이후 계약 기간을 갱신, 시급 변경 | 미래 계약 별도 저장, 현재 시급은 기준일까지 변경 없음 |
| 7 | 변동근무 신규 계약 또는 기간 내 조건 변경: 날짜별 근무시간, 휴게시간 설정 | 날짜별 일정 저장, 자정 교차 검증, 겹치는 계약 차단 |
| 8 | 이름/사번/전화번호 검색 및 직책/지점/재직 상태 복합 필터 | 정확한 행과 결과 건수 표시 |
| 9 | 계약 시급 헤더 연속 클릭 | 숫자 기준 오름차순/내림차순, 계약 없는 직원은 뒤쪽 |
| 10 | 행 더블클릭→직원 상세→계약 이력→직원별 감사 로그→명부 복귀 | 해당 직원의 이력만 표시, 필터 및 선택 복원 |
| 11 | 휴직·복직·퇴직 변경 (카드나 미종료 근무가 없는 가상 직원) | 상태 변경 및 필터 반영, 기존 계약 보존 |
| 12 | 일반 관리자 로그인하여 직원 정보 수정 및 상세 진입 | 직원 수정 가능, 감사 로그 기능 미노출 |
| 13 | 프로그램 재실행 | 기존 직원 및 계약 데이터 유지 |
| 14 | 짧은 세션 만료 옵션으로 상세 화면에서 대기 | 자동 로그아웃 및 보호 화면 정리 |

세션 만료 테스트:

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR --idle-timeout-seconds 10
```

커밋 권장 메시지:

```powershell
git add tests/test_admin_employee_contract_integration.py STEP19_20_README.md STEP19_20_TEST_RESULTS.txt
git commit -m "test(employee): verify employee and employment contract workflows end to end"
```
