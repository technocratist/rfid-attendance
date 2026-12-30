# STEP 19.14.2.10 — 근로계약 UI·자동 계산·시간 검증·감사 로그 통합 테스트

## 적용 범위

STEP 19.14.2.1~9 및 요일 버튼 UI 수정이 적용된 프로젝트 루트에 이 ZIP의 파일을 경로대로 추가합니다. 
이번 패치는 테스트 코드와 문서만 추가합니다. 기존 GUI, Service, Repository, SQLite v7 스키마, CLI·직원용 GUI 동작을 수정하지 않습니다. 별도 마이그레이션이나 패키지 설치는 필요하지 않습니다.

## 테스트 설계

- `tests/test_admin_contract_acceptance.py`의 9개 테스트 메서드(잘못된 입력은 subTest로 여러 사례 포함).
- Tcl 변수를 사용하는 실제 폼의 계산/검증/저장 콜백, 실제 Service 및 Repository, 임시 SQLite v7 DB, 공통 감사 로그 조회 Service를 연동합니다. 물리 RFID 태그 대신 기존 AttendanceService를 통한 가상 태그를 사용하여 기록 보존을 검증합니다.
- 실제 Tkinter 테스트 2개는 정상 근무 요일 버튼, 스타일 토글, 월별 달력 버튼, 날짜 선택, 표시 결과, 저장 및 재조회, 감사 로그 페이지까지 검사합니다. 디스플레이가 없는 환경에서는 해당 2개를 skip합니다.
- 모든 자동 테스트 DB는 임시 디렉터리에서 신규 생성합니다. `data/attendance_dev_test.db`, `data/attendance.db`, `data/attendance_test_v4.db` 등을 직접 사용하거나 변경하지 않습니다.
- 기존 STEP 19.14.2.8~9의 v5→v6→v7 데이터 보존, 신규 등록·정보 정정·조건 변경·갱신 테스트와 함께 실행합니다.
- 주 40시간 상한 등은 기존 프로그램의 검증 규칙에 대한 회귀 테스트입니다. STEP 24의 실 지급 및 노동법 규칙을 새로 구현하는 단계가 아닙니다.

| 테스트 | 기대 결과 |
| --- | --- |
| 월·화·수 18:00~23:30, 휴게 20:00~20:30 | 일 5시간 30분, 휴게 30분, 일 순 5시간, 주 순 15시간 |
| 선택 요일 추가(주 4일) | 주 순 20시간으로 갱신 |
| 주 2일 22:00~익일 06:00, 휴게 익일 01:00~01:30 | 일 순 7시간 30분, 주 순 15시간, 익일 분 오프셋 저장 |
| 근무/휴게시간 오류 10가지 | 자동 계산값 무효화, 저장 및 계약 감사 로그 생성 차단 |
| 변동근무 날짜/시간 오류 6가지 | 계약 밖 일정, 미입력, 잘못된 휴게, 익일 중복 등 저장 차단 |
| 1월 및 2월 변동근무 | 월별 순근로시간 분리, 날짜 지정 해제 반영, 주 계약시간과 별도 저장 |
| 고정→변동 조건 변경 | 적용 경계일 분리, 이전 계약·RFID 기록 보존, 전후 감사 JSON 일치 |
| 확인 취소 / 확인 중 세션 만료 | 서비스 호출·계약 저장 차단(인증 관련 감사 이벤트는 별도로 기록될 수 있음) |
| 중복 계약 등록 | Service 단계에서 차단, DB와 계약 감사 로그 불변 |
| 실제 고정근무 UI | 요일 버튼 토글·오류 표시·재조회·주간 표기 19:30 / 3일 / 월·화·수 |
| 실제 변동근무 UI 및 감사 로그 | 월 전환, 계약 밖 날짜 비활성, 월별 합계·선택 해제, 저장·복원·감사 상세 표시 |

## 자동 테스트 (PowerShell)

프로젝트 루트에서 기존 가상환경을 활성화한 뒤 실행합니다.

```powershell
python -m unittest discover -s tests -p "test_admin_contract_acceptance.py" -v
python -m unittest discover -s tests -p "test_admin_contract_integration_v7.py" -v
python -m unittest discover -s tests -p "test_admin_contract_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_variable_schedule.py" -v
python -m unittest discover -s tests -p "test_admin_employment*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

신규 전용 테스트는 Windows GUI 실행 환경에서 Ran 9 tests / OK (skip 0)를 목표로 합니다. 
실제 GUI 테스트는 본 환경의 디스플레이 제한으로 미검증입니다. Windows에서 결과를 확인한 뒤 완료 처리하십시오.

## 수동 테스트 (기존 개발용 DB)

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

운영 DB 대신 테스트 DB와 기간이 겹치지 않는 신규 테스트 직원/계약을 사용합니다.

1. 고정근무 월·화·수 선택 및 10:00~17:00, 13:00~13:30 입력: 일 순 6시간 30분, 주 순 19시간 30분. 목록은 `19:30 / 3일 / 월·화·수`.
2. 요일 추가/해제 시 주 순근로시간 즉시 갱신. 저장 후 정보 정정에서 요일과 시간 복원 확인.
3. 근무 22:00~06:00, 휴게 01:00~01:30: 익일 표기와 일 순 7시간 30분 확인.
4. 잘못된 HH:MM, 휴게 구간이 근무 밖, 근무 시작=종료, 요일 미선택: 오류 표시 및 저장 불가 확인.
5. 변동근무 달력에서 1월·2월을 전환하여 계약 기간 내 날짜 지정, 시각·휴게 입력, 날짜별 저장 및 월별 예정 시간 확인. 계약 기간 밖 날짜는 지정 불가. 전날 야간근무와 겹치는 다음날 일정 저장 차단.
6. 신규 등록·정보 정정·조건 변경·갱신 후 해당 계약 이력과 적용 기간 확인. 변경 전의 계약과 기존 출퇴근 기록 보존 확인.
7. 최고 관리자 감사 로그 화면에서 업무 유형 "근로계약 관리" 선택 → 처리 관리자, 변경 사유, 변경 전후 근무 요일·시간·휴게 구간, 변동근무 날짜 확인.
8. 저장 확인 취소 후 신규 계약 및 계약 변경 감사 로그가 생성되지 않는지 확인.

## Git Commit

```powershell
git add tests/test_admin_contract_acceptance.py STEP19_14_2_10_README.md STEP19_14_2_10_TEST_RESULTS.txt
git commit -m "test(employment): add end-to-end schedule and audit regression coverage"
```
