# STEP 22-C PART 3 · 대타근무 달력 연동

## 설치

STEP 22-B PART 3 → 22-C PART 1 → PART 2 적용본을 기준으로 만든 변경 파일입니다. 관리자 GUI를 종료하고 로컬 수정분을 커밋하거나 보관한 후 프로젝트 루트에 app, tests 폴더를 병합합니다. 기존 폴더 전체를 삭제하지 마세요. DB 파일, EXE, 추가 패키지 및 신규 마이그레이션은 없습니다.

```powershell
python -m scripts.migrate_substitutions --db data/attendance_dev_test.db --check
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

검사 결과 schema=10일 때 GUI를 실행합니다. v9이면 PART 1의 백업·마이그레이션 절차를 먼저 따르세요. 이미 v10을 지원하는 직원용 프로그램은 이번 변경으로 다시 빌드할 필요가 없습니다.

## 사용과 검증

1. 근무 일정의 전체 근무 달력 또는 직원 명부에서 연 개인 달력에서 정상 근무 예정일을 선택합니다. 일정 설정에서 원래 근무 구간을 선택하고 대타 등록을 누릅니다. 원래 직원과 일정이 고정됩니다. 기존 배정이 있으면 첫 잔여 구간을 제안합니다. 휴게 분량만 있고 시각이 없으면 직접 구간을 확인해 입력하세요.
2. 예를 들어 휴게 없는 15시~21시 정상 근무에 B를 15시~18시로 지정합니다. 실제 근무지와 사유를 확인하고 저장합니다. 원래 직원은 일부 대체, B는 대타 3시간입니다. 달력에서 상대방과 시간을 확인하고 상세 사유가 노출되지 않는지 봅니다.
3. 같은 일정에 C를 18시~21시로 추가합니다. 원래 직원은 전체 대체이며 해당 근무의 남은 예정 시간은 0입니다. 결근 처리나 RFID 실적 변경은 없습니다. B와 C는 각각 3시간입니다.
4. 근무 일정 → 대타근무 관리에서 C를 다른 직원으로 교체한 후 새 배정만 취소합니다. B는 그대로 남고 원래 직원의 18시~21시가 복원됩니다. 취소된 대타는 합산하지 않습니다. 최고 관리자로 감사 로그에서 등록·교체·취소를 확인합니다.
5. 연결된 양쪽 일정의 일반 편집·취소·휴무 제한 및 일정 재생성 후 보존을 확인하세요. 오늘 자정(KST) 이후 끝나는 원본에 활성 배정이 있으면 관련 직원 비활성화·퇴직·삭제가 제한됩니다. 먼저 대타근무 관리에서 배정을 해소하세요.
6. 같은 날 정상 근무와 대타가 겹치지 않는 직원의 월별 순근무 합계를 확인합니다. 야간 일정은 해당 일정 시작일 기준으로 집계하며 익일 이월 표시는 중복 합산하지 않습니다. 소속 필터는 직원 소속 기준입니다. 직원 명부로 돌아가면 검색 조건을 유지합니다.

## 테스트

```powershell
python -m unittest discover -s tests -p "test_admin_substitution_integration.py" -v
python -m unittest discover -s tests -p "test_admin_substitution*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

첨부 결과는 Linux에서 모듈별로 실행한 결과입니다. 실제 Windows 창의 배치, 중첩 팝업 포커스·세션 만료, 저장 후 화면 갱신은 Windows에서도 확인하세요.
