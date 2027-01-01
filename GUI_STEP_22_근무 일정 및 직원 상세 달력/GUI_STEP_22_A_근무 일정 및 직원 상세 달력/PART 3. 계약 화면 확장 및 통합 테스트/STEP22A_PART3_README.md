# STEP 22-A PART 3 — 계약 화면 확장 및 통합 테스트

## 적용 전제
STEP 22-A PART 1(v9 마이그레이션)과 PART 2(일정 생성·동기화 서비스)가 적용된 프로젝트에 이 ZIP을 덮어씁니다. 실행 중인 관리자 GUI를 종료한 후 소스를 교체하세요. 이 패치는 소스와 테스트만 포함하며 DB, 설정, EXE는 포함하지 않습니다. 추가 스키마 변경 및 패키지 설치가 필요하지 않습니다.

## 변경 기능
- 고정근무 근로계약의 기존 공통 시간표와 요일별 시간표를 선택할 수 있습니다.
- 월~일 선택에 따라 각 요일의 출근·퇴근·휴게 시작·휴게 종료 입력칸 활성화를 제어합니다.
- 자정 교차 퇴근, 일별 순근로시간 및 주간 순근로시간을 계산하며 기존 도메인 검증(겹침 포함)을 재사용합니다.
- 신규 계약, 정정, 조건 변경, 갱신 저장 전에 일정 추가·변경·취소·유지·보호·충돌 상세를 보여줍니다. 승인한 미리보기가 더 이상 유효하지 않으면 저장하지 않습니다.
- 사이드바의 근무 일정에서 현재 지점의 직원별 일정 미리보기 및 일괄 생성/기간 연장(최대 366일)을 수행할 수 있습니다. 대상별 성공/실패를 표시합니다. 직원별 독립 트랜잭션으로 실행하며 중단 시 완료된 처리만 보존합니다.
- 계약 이력, 직원 명부, 허용된 감사 로그에서 요일별 시간 정보를 표시합니다.
- 본 단계에서 정상 근무 일정을 생성하지만 직원 상세 월별 달력 및 대타근무 GUI는 후속 개발 범위입니다.

## Windows 수동 테스트
프로젝트 루트에서:
```powershell
python -c "import sqlite3; from contextlib import closing; from pathlib import Path; p=Path('data/attendance_dev_test.db').resolve(); assert p.is_file(); c=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True); print('Schema:',c.execute('PRAGMA user_version').fetchone()[0]); c.close()"
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```
스키마 v9인지 확인하세요. v8이라면 기존 PART 1 마이그레이션 절차를 먼저 수행합니다. 이미 v9인 DB는 다시 마이그레이션하지 않습니다.

1. 직원 관리 → 직원 선택 → 근로계약 관리 → 신규 계약 → 고정근무 → 요일별 시간 다르게 선택.
2. 월·목·금 선택. 월 18:00~23:30, 휴게 20:00~20:30; 목 18:00~23:00, 휴게 20:00~20:30; 금 18:00~익일 01:00, 휴게 22:00~22:30. 순근로시간은 각각 5시간, 4시간 30분, 6시간 30분으로 주 16시간.
3. 미선택 요일 입력이 비활성인지 확인. 토요일을 추가/해제하고 주 합계 확인. 근무시간 외 휴게 또는 일요일 야간과 월요일 일정 겹침을 입력하면 저장 차단되는지 확인.
4. 저장 시 미리보기에서 추가/변경/취소/유지/보호/충돌 건수 및 날짜별 상세를 확인. 취소하면 계약·일정이 저장되지 않아야 하고 승인 시 함께 저장되어야 합니다.
5. 계약 정보 정정 및 변경·갱신 시 기존 이력과 확정·보호 일정이 보존되는지 확인.
6. 근무 일정 메뉴에서 시작/종료일 선택 → 일정 생성 미리보기 → 확인된 일정 생성. 직원별 결과와 건수를 확인하고 같은 기간을 다시 생성해 중복이 없는지 확인. 기간을 늘려 다시 생성.
7. 직원 명부·계약 이력·감사 로그(최고 관리자)에서 요일별 시간표 표시 확인.
8. 일괄 처리 도중 나머지 중단, 화면 전환, 로그아웃 후 미완료 직원의 일정이 추가되지 않는지 확인.

## 테스트
```powershell
python -m unittest discover -s tests -p "test_admin_schedule_gui_integration.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```
전체 회귀는 개발 환경에서 테스트 모듈별로 독립 프로세스에서 실행했습니다. Windows 실제 Tkinter UI 및 RFID 장치 동작은 현지 검증이 필요합니다. 실제 운영 DB 대신 attendance_dev_test.db에서 수동 테스트하세요. 운영 DB는 이 패치가 직접 수정하지 않습니다.

## Commit
```powershell
git commit -m "feat(schedule): integrate weekday contract editor and schedule generation previews" -m "Add per-weekday shifts and breaks, branch-scoped batch generation, schedule history display and integration tests"
```
