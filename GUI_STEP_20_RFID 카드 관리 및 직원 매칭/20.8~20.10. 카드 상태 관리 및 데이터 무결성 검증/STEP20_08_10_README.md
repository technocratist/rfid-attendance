# STEP 20.8~20.10 — 카드 상태 관리·사고 처리·데이터 무결성

STEP 20.1~20.7 패치가 적용된 프로젝트에 이 ZIP의 폴더 구조대로 덮어씁니다.
운영 DB 파일은 패치에 포함하지 않았습니다. 추가 Python 패키지는 필요하지 않습니다.

## 중요: SQLite v8 및 EXE 호환성

기존 ENABLED(사용 가능), DISABLED(비활성), LOST(분실), RETIRED(폐기)를 유지하고
DAMAGED(파손), DEFECTIVE(불량)를 추가했습니다. v8에서는 사고 이력 테이블
rfid_card_incidents와 지점별 정규화 UID 고유 인덱스를 추가합니다.

**이전 v7까지만 지원하는 직원용 EXE는 v8 DB를 열 수 없습니다.**
운영 DB에 적용하기 전 직원용 Python 소스 및 실제 배포 EXE를 업데이트하고 검증해야 합니다.
기존 GUI/CLI가 실행 중인 상태에서 스키마를 변경하지 마십시오. 관리자 GUI, 직원용 CLI/GUI,
감독 프로세스, 자동 실행 예약 작업을 포함해 DB 접근 프로그램을 모두 정상 종료합니다.
예: 실제 GUI 자동 실행 사용 중인 경우 `windows\manage_gui_exe.ps1 -Action Disable`.
예약 작업 비활성화만으로 이미 실행 중인 프로그램이 종료된다고 가정하지 마십시오.

### 개발 DB부터 마이그레이션

프로젝트 루트 PowerShell에서 실행하고 각 명령의 성공 여부를 확인합니다.

```powershell
python -m scripts.migrate_card_states --db data/attendance_dev_test.db --check
python -m scripts.migrate_card_states --db data/attendance_dev_test.db --apply
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

--check는 읽기 전용입니다. --apply는 v7 데이터의 독립 백업을 생성한 뒤 v8로 변경합니다.
이미 v8이면 검사 후 아무 변경 없이 종료합니다. v7 이전 DB는 기존 순차 마이그레이션을 먼저 적용합니다.
대소문자/공백 정규화 결과 동일 UID가 존재하면 자동 병합/삭제하지 않고 사전 검사에서 중단합니다.
카드 테이블에 예상하지 못한 추가 컬럼 또는 객체 의존성 문제가 있으면 실패하고 롤백합니다.

v8은 원본 rfid_cards 행의 7개 필드와 UUID를 그대로 보존하며 부모 테이블만 재작성합니다.
오프라인 마이그레이션의 해당 연결에서만 FK를 잠시 비활성화하고, 커밋 전에
integrity_check / foreign_key_check 및 기존 카드 데이터 보존 여부를 검증합니다.
일반 프로그램 및 Service의 FK 검증, WAL 설정은 변경하지 않습니다.

### 운영 DB, 기타 테스트 DB (개발 DB 검증 이후)

실제 파일이 존재하고 --check 결과가 v7 또는 v8인 경우에만 각각 적용합니다.
운영 DB 스키마 변경은 실제 사용자가 실행합니다. ZIP 적용만으로는 DB 버전이 바뀌지 않습니다.

```powershell
python -m scripts.migrate_card_states --db data/attendance.db --check
python -m scripts.migrate_card_states --db data/attendance.db --apply
python -m scripts.migrate_card_states --db data/attendance_test_v4.db --check
python -m scripts.migrate_card_states --db data/attendance_test_v4.db --apply
```

마이그레이션 전 백업 파일명은 예를 들어 attendance.pre_v8_20261231T..._xxxxxxxx.db입니다.
생성된 백업은 그대로 보존하십시오. 현재 DB를 과거 백업으로 직접 덮어쓰지 마십시오.
v7 백업은 v8 이후 추가 출퇴근 기록은 포함하지 않으므로, 운영 롤백이 필요하면 별도 복구
절차와 데이터 보존 검토가 필요합니다.

직원용 GUI EXE를 운영 중인 경우 기존 gui_dist를 별도 위치로 이동한 뒤
다음 명령을 실행합니다.

```powershell
.\windows\build_gui.ps1
```

CLI EXE 사용 시에도 기존 cli_dist를 별도 위치로 이동한 뒤 `.\windows\build_cli.ps1`
실행으로 v8 지원 빌드를 준비합니다. 테스트 DB를 연결한 별도 설정으로 Windows 부팅/출퇴근/백업
검증 후 실제 설정과 자동 실행을 연동하십시오. 기존 EXE는 별도 보존하고, 전환 전 운영을 정지합니다.
본 패치는 Windows EXE 자체를 빌드하지 않았습니다.

## 상태별 정책

| 상태 | 정책 |
|---|---|
| ENABLED | 유효한 직원에게 할당되었을 때 출퇴근 가능 |
| DISABLED | 출퇴근 차단, 기존 할당은 유지. 재활성화 가능 |
| LOST | 분실 등록, 출퇴근 차단, 기존 할당 종료 |
| DAMAGED | 파손 등록, 출퇴근 차단, 기존 할당 종료 |
| DEFECTIVE | 불량 등록, 출퇴근 차단, 기존 할당 종료 |
| RETIRED | 과거 폐기 카드 유지. 출퇴근 불가 |

v8에서는 분실·파손·불량·폐기 물리 카드를 재활성화하지 않는 정책을 채택했습니다.
비활성화는 기존과 같이 현재 근무 중인 직원에게 적용할 수 없습니다.
단 분실 등의 사고는 즉시 사용을 차단해야 하므로 미종료 근무 중에도 종료 이전의
카드 할당을 회수할 수 있습니다. 대체 지급은 동일 직원에게만 허용하고
기존 출근 기록과 퇴근 이벤트를 연결합니다. 카드 회수/일반 재할당 정책은 유지합니다.

## GUI 작업

1. 관리자 GUI RFID 카드 관리에서 카드 선택 → 활성화 / 비활성화.
2. 카드 선택 → 분실·파손·불량 → 상태 선택, 사유 입력.
3. 기존 직원이 있었다면 선택적으로 미할당 대체 카드를 검색/선택하여 동시에 지급.
   대체 카드가 준비되지 않았다면 선택 없이 사고 처리합니다.
4. 이후 신규 카드 등록 화면에서 새로운 UID를 등록합니다. 기존 카드 관리 번호를 재사용할 수 있습니다.
5. 사고 처리된 원래 카드를 명부에서 선택 → 대체 카드 지급 → 미할당 카드 선택/저장.
   기존 직원이 퇴직 등으로 부적격하거나 이미 다른 지급 이력이 있으면 차단합니다.
   v7에서 이미 분실/폐기된 카드는 v8 사고 이력을 임의로 만들어내지 않습니다.
6. 동시에 사고 처리+대체 지급을 선택한 경우 전체 작업을 한 트랜잭션으로 처리합니다.
   대체 카드 충돌 등의 실패가 있으면 사고 처리 자체도 롤백하므로, 즉시 차단이 필요할 때는
   대체 카드를 선택하지 않고 먼저 사고를 처리하십시오.
7. 기존 RFID 신규 등록 시 HID 잠금 정책을 그대로 사용합니다.
   사고/대체 지급 화면은 등록된 카드 선택만 수행하며 UID 태그 입력을 받지 않습니다.

rfid_card_incidents에는 사유/처리자/처리 시각/원본 및 대체 할당 ID를 저장합니다.
카드 상태 변경과 할당 회수·지급은 기존 AuditService를 사용하여 고정 이벤트를 기록합니다.
관리자 감사 로그 화면의 카드 업무 유형 확장은 예정대로 STEP 20.13에서 진행합니다.
감사 로그에 원본 UID 및 자유 입력 사유를 추가 노출하지 않습니다.

## 수동 테스트 — 반드시 개발 DB 사용

| 번호 | 작업 | 기대 결과 |
|---|---|---|
| 1 | 기존 지급 카드 비활성화 | 할당 유지, 상태만 변경 |
| 2 | 비활성 카드 RFID 태그 | INACTIVE / CARD_DISABLED |
| 3 | 재활성화 후 정상 출퇴근 | 정상 처리, 기존 할당 유지 |
| 4 | 분실 처리, 사유 입력 | LOST, 기존 할당 종료 |
| 5 | 분실 카드 태그 | INACTIVE / CARD_LOST |
| 6 | 파손 처리 및 태그 | INACTIVE / CARD_DAMAGED |
| 7 | 불량 처리 및 태그 | INACTIVE / CARD_DEFECTIVE |
| 8 | 사고 처리 카드 활성화 시도 | 차단 |
| 9 | 사고 처리와 동시에 다른 카드 선택 | 동일 직원에게 원자적 대체 지급 |
| 10 | 사고 처리 후 새 UID로 기존 번호 등록 | 등록 허용, 과거 카드 보존 |
| 11 | 원래 사고 카드 선택 → 대체 지급 | 신규 할당 UUID 생성 |
| 12 | 동일 사고 반복 대체 지급 | 차단 |
| 13 | 출근 중 기존 카드 분실 → 대체 → 퇴근 | 원본 출근 기록 정상 종료 |
| 14 | 이미 지급된 대체 카드 선택 | 선택 제외/저장 차단 |
| 15 | 동일 UID 재등록 | 저장 차단 |
| 16 | UID 대소문자/공백만 바꿔 등록 | 저장 차단 |
| 17 | 카드/직원 중복 지급 | 저장 차단 |
| 18 | 확인 취소 또는 세션 만료 | 미확정 작업 폐기 |
| 19 | 재실행 후 사고 및 대체 이력 조회 | 데이터 유지 |
| 20 | DB 백업 후 별도 DB 복구 | v8, 무결성 및 데이터 보존 |

## 테스트 명령

```powershell
python -m unittest discover -s tests -p "test_admin_card_state_integrity.py" -v
python -m unittest discover -s tests -p "test_admin_rfid_card_core.py" -v
python -m unittest discover -s tests -p "test_admin_card_registration_gui.py" -v
python -m unittest discover -s tests -p "test_admin_card_assignment_gui.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

실제 Windows 화면 및 USB RFID 장치 검증은 별도 수행이 필요합니다.
테스트 결과의 전체 실행 여부/제약은 TEST_RESULTS 참조.

## Git commit

```powershell
git add app scripts/migrate_card_states.py tests/test_admin_card_state_integrity.py tests/test_admin_integration.py STEP20_08_10_README.md STEP20_08_10_TEST_RESULTS.txt
git commit -m "feat(rfid): manage card incidents and replacement with schema v8 integrity guards"
```

다음: STEP 20.11~20.13 카드 할당 이력 조회, 직원 관리 화면 통합, 감사 로그 GUI 통합.
