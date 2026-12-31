# STEP 20.15 — 관리자 권한 기반 RFID 카드 UID 조회

## 적용 기준
STEP 20.14 및 STEP 21 PART 4/4.1(실시간 갱신), 관리자 인증 트랜잭션 hotfix까지 적용된 프로젝트를 기준으로 작성.
이 ZIP은 변경 파일만 포함합니다. 프로젝트 루트에서 동일한 상대 경로에 덮어쓰세요.
출퇴근 기록 조회 화면, 직원용 CLI·GUI, DB 스키마 v8 및 운영 데이터는 수정하지 않습니다.

## 권한 정책
| 기능 | SUPER_ADMIN | ADMIN |
| --- | --- | --- |
| RFID 카드 관리 명부의 UID | 전체 (선행 0 보존) | 끝 4자리 마스킹 (4자리 이하 전부 숨김) |
| UID 검색 (부분 일치/전체) | 허용 | UID 필드는 검색 제외 |
| UID 열 정렬 | 허용 | 차단 |
| 선택된 카드 UID 복사 | 허용 | 차단 |
| 관리번호·직원 이름·사번 검색 | 허용 | 허용 |
| 신규 등록 입력창에 태그한 UID 표시 | 유지 | 유지 |
| 등록/할당/회수/재할당/상태 변경/대체 카드 지급 | 기존 권한 유지 | 기존 권한 유지 |
| 직원 명부·할당 이력의 UID | 기존 마스킹 유지 | 기존 마스킹 유지 |
| 전체 UID 일괄 Excel 내보내기 | 이번 단계에 미포함 | 이번 단계에 미포함 |

Service가 DB에서 검증된 세션의 역할을 이용하여 반환 DTO를 제한합니다. GUI에서 role 값을 전달하거나 UID 표시만 바꾸는 방식이 아닙니다. 일반 관리자 검색은 SQL의 UID 조건 자체를 제외하므로 결과 건수로 UID를 추측하는 검색도 차단됩니다. 신규 등록 시 중복 UID 검사는 데이터 무결성을 위해 유지합니다. 등록/갱신 반환값도 일반 관리자에게는 마스킹합니다. DB의 UID는 변경하지 않습니다.
기존 등록/할당/상태 변경의 트랜잭션과 감사 로그, 카드 버전 비교는 유지합니다. 일반 관리자의 마스킹된 RfidCard 스냅샷은 동일 권한으로 투영한 실제 값과 비교하고, 내부 Repository에는 원본 스냅샷만 전달합니다.

UID 복사는 새 조회를 통해 현재 세션·권한·지점 범위를 재검증하고 선택 카드의 원본 UID를 클립보드에 복사합니다. 성공 메시지에 UID를 출력하지 않으며 기존 변경 감사 로그에 UID를 기록하지 않습니다. 별도 UID 조회/복사 감사 이벤트는 이번 단계에 추가하지 않았습니다. 권한이 없는 관리자에게는 복사 버튼이 비활성화됩니다.
명부 외 직원 카드 선택/할당 이력 등 기존 보조 화면은 마스킹을 유지합니다. OS 클립보드와 클립보드 이력에는 사용자가 명시적으로 복사한 값이 남을 수 있습니다. 마스킹은 애플리케이션 수준의 접근 제어로, SQLite 파일을 직접 열 수 있는 OS 권한이나 물리 카드 복제를 차단하지는 않습니다.

## Windows 수동 테스트
PowerShell, 프로젝트 루트:

```powershell
python admin_gui.py --db data/attendance_dev_test.db --branch-code BR
```

| 번호 | 절차 | 기대 결과 |
| --- | --- | --- |
| 1 | 최고 관리자 로그인 → RFID 카드 관리 | 전체 UID, 선행 0 유지 |
| 2 | UID 전체/일부 문자열 검색 | 일치 카드 조회 |
| 3 | UID 헤더 클릭 | UID 기준 오름차순/내림차순 |
| 4 | 카드 행 선택 → UID 복사 → 메모장 붙여넣기 | 원본 UID만 붙여넣기 |
| 5 | 선택 해제 | 복사 버튼 비활성 |
| 6 | 로그아웃 → 일반 관리자 로그인 → RFID 카드 관리 | ****9251 등 마스킹 |
| 7 | 카드 UID로 검색 (다른 검색 필드와 중복되지 않는 값) | 0건, UID 정렬 차단 |
| 8 | 카드 관리 번호 또는 직원명으로 검색 | 정상 조회 |
| 9 | 일반 관리자로 카드 선택 | UID 복사 버튼 비활성 |
| 10 | 미등록 실물 카드로 신규 등록 | 입력된 UID 표시, 저장 이후 명부 마스킹 |
| 11 | 일반 관리자로 카드 할당·회수·상태 변경 | 기존 기능 정상 |
| 12 | 로그아웃·재로그인 후 최고 관리자 조회 | 기존 UID 및 데이터 보존 |

테스트 직원과 미등록 카드만 사용하세요. 클립보드 이력에 UID가 남지 않도록 테스트 후 지워 주세요.

## 자동 테스트
```powershell
python -m unittest discover -s tests -p "test_admin_card_uid_permissions.py" -v
python -m unittest discover -s tests -p "test_admin_*card*.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

DB 마이그레이션, 외부 패키지 추가, 직원용 EXE 재빌드는 불필요합니다.
관리자 EXE를 이미 개인적으로 만들어 사용하는 경우에만 관리자 프로그램 다시 빌드가 필요합니다.

## Git commit
```powershell
git add app/models/rfid_card.py app/repositories/card_repository.py app/services/rfid_card_service.py app/gui/application.py app/gui/pages/cards.py tests/test_admin_card_uid_permissions.py STEP20_15_README.md STEP20_15_TEST_RESULTS.txt
git commit -m "feat(rfid): restrict full card UID visibility, search and copy to super admins"
```
