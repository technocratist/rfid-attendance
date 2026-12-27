# STEP 18.1 — 관리자 계정 Repository 확장

## 적용

STEP 17.8까지 적용한 프로젝트 루트에 ZIP 내용을 병합합니다.
기존 STEP 17.7/17.8 관리자 GUI 및 인증 프로토타입을 기반으로 작성했습니다.
이번 ZIP에는 신규 및 변경 소스/테스트와 검증 문서만 포함됩니다.
운영 DB, 설정, EXE, 가상환경, 운영 계정은 포함하지 않습니다.

## DB 설계

기존 app/database/schema_v1.sql의 admin_users를 그대로 사용합니다.

| 열 | 타입/제약 | 역할 |
|---|---|---|
| admin_id | TEXT PRIMARY KEY | 불변 계정 식별자, 기존 감사/업무 FK의 참조 대상 |
| username | TEXT NOT NULL UNIQUE COLLATE NOCASE | 로그인 아이디 |
| password_hash | TEXT NOT NULL | 인코딩된 비밀번호 해시 |
| display_name | TEXT NOT NULL | 관리자 이름 |
| is_active | INTEGER 0/1 | 계정 활성/비활성 상태 |
| created_at | INTEGER | 생성 UTC epoch 초 |
| updated_at | INTEGER | 최종 변경 UTC epoch 초 |

DB 스키마 버전은 v1을 유지합니다. WAL/공통 DB 연결 정책 및 외래 키 설정은 변경하지 않습니다.
기존 계정 또는 비활성 테스트 계정 등은 삭제/수정하지 않습니다.

## 모델 분리

- AdminAccount: 계정 ID, 로그인 아이디, 이름, 활성 상태, 생성/변경 시각.
  비밀번호 해시 필드가 없으므로 향후 관리자 명부/GUI 데이터로 사용합니다.
- AdminAccountCredential: 인증 Service 내부에서만 사용하는 AdminAccount와 password_hash.
  repr에 해시가 출력되지 않습니다. 직렬화하거나 GUI에 반환하지 마세요.
- 기존 AdminCredential, AdminSession, AuthThrottle 등은 기존 로그인 호환용으로 유지합니다.

## Repository API

| 메서드 | 역할 |
|---|---|
| get_account_by_id | 고유 admin_id로 계정 정보 조회 |
| get_account_by_username | 로그인 아이디로 계정 정보 조회 |
| get_credential_by_id | 내부 세션/인증 검증용 해시 조회 |
| get_credential_by_username | 내부 로그인 검증용 해시 조회 |
| list_accounts(active_only=False) | 전체 관리자 명부 또는 활성 관리자만 조회 |
| username_exists | 활성/비활성 관계없이 기존 아이디 사용 여부 판정 |
| count_accounts(active_only=False) | 계정 수/활성 계정 수 조회 |
| create_account | 관리자 계정 생성. 반드시 기존 형식의 해시만 입력 |
| update_display_name | 이름 수정 및 updated_at 갱신 |
| set_account_active | 활성화/비활성화; 마지막 활성 관리자 비활성화 차단 |
| replace_password_hash | 활성 계정의 기존 해시 일치 시에만 새 해시 저장 |

admin_id 및 username은 이번 단계에선 변경하지 않으며, 이름/활성화/비밀번호 해시를
각각 별도 메서드로 변경합니다. 업무/감사 기록을 보존하기 위해 계정 삭제 API는 제공하지 않습니다.
이름/상태가 이미 동일하면 False를 반환하므로 서비스에서 불필요한 감사 기록 생성을 피할 수 있습니다.

username 조회 및 중복 판정은 기존 SQLite UNIQUE COLLATE NOCASE 제약과 동일합니다.
ASCII 영문 대소문자를 구분하지 않습니다(예: Alice/ALICE).
Unicode 전체의 대소문자 접기 및 정규화를 제공하는 제약은 아닙니다.
신규 ID 허용 문자·길이·정규화 정책은 STEP 18.2에서 명세합니다.
비활성 계정도 동일한 아이디를 예약하므로 새 계정에서 재사용할 수 없습니다.
중복 조회는 사전 안내용이며, 실제 등록 SQL의 UNIQUE 제약으로 최종 중복을 방지합니다.
중복 등록 시 기존 계정을 덮어쓰거나 수정하지 않습니다.

## 보안 및 트랜잭션

모든 새 계정 변경 메서드는 caller-owned transaction이 있어야 실행합니다.
향후 Service는 기존 정책에 따라 BEGIN IMMEDIATE로 쓰기 트랜잭션을 열고,
인증/인가, 최초 관리자 판단, 감사 로그 및 계정 변경을 같은 트랜잭션에서 처리해야 합니다.
Repository는 COMMIT/ROLLBACK 또는 DB 연결 생성/종료를 직접 수행하지 않습니다.
일반 SQL은 파라미터 바인딩으로 수행하며 계정 관련 예외에는 원본 자격 증명을 포함하지 않습니다.

- 해시 생성은 Repository의 책임이 아닙니다. 기존 scrypt 인코딩 형식 검사만 재사용하여
  평문 또는 형식에 맞지 않는 해시의 신규 저장을 차단합니다.
- 기존 비활성 계정의 해시 형식이 지원되지 않으면 활성화하지 않습니다.
  기존 DB에 이미 저장된 비표준 값을 자동 변환하거나 삭제하지 않습니다.
- 마지막 활성 계정의 비활성화 여부는 같은 UPDATE 문에서 다른 활성 계정 존재를 검사합니다.
  단순한 사전 count 조회만으로 판단하지 않습니다.
- 기존 해시 교체는 활성 계정 + 예상 기존 해시 조건의 비교·교체 방식을 사용합니다.
- AdminAccount에는 해시가 포함되지 않습니다. 인증 전용 Credential 객체는 UI에서 사용하지 않습니다.
- Repository 자체는 사용자의 인증 여부, 최초 등록 허용 여부, 추가 계정 생성 권한을 판단하지 않습니다.
  직접 GUI에서 호출하지 말고 STEP 18.2/18.8의 보호된 Service를 통해 사용해야 합니다.
- 별도 감사 로그를 자동 생성하지 않습니다. 기존 AuditService.track()과 같은 트랜잭션에서
  연동할 수 있으며 이번 테스트에서 감사 로그 해시 비노출 및 실패 시 롤백을 확인했습니다.
- 기존 get_admin, insert_admin, update_password, other_active_exists 및 throttle API는 유지합니다.
  insert_admin/update_password는 기존 AuthService의 트랜잭션 내에서 해시 형식을 추가 검증합니다.
- STEP 18.1의 다중 계정 Repository는 아직 실제 로그인 UI/Service에 연결되지 않습니다.
  현재 로그인은 기존 단일 admin 계정 방식으로 그대로 동작합니다.
  최초 계정 등록 및 다른 아이디로 로그인하는 기능은 이후 단계에서 개발합니다.
  기존 비활성/비표준 데이터가 있는 DB의 최초 등록 정책도 STEP 18.2에서 정합니다.

## 테스트

프로젝트 루트 PowerShell의 기존 가상환경에서:

    python -m unittest discover -s tests -p "test_admin_repository.py" -v

신규 Repository 테스트 27개. 임시 DB에 실제 schema_v1.sql을 적용하고,
다중 계정 CRUD(물리 삭제 제외), 조회 projection, 중복, 비활성화, 해시 유효 형식,
SQL 파라미터, 비정상 입력, 트랜잭션/읽기 전용/감사 롤백, 기존 DB 스키마 보존을 검증합니다.
동시 변경 방지의 SQL guard는 별도의 연결/연속 쓰기 트랜잭션으로 검증합니다.
동시에 경쟁하는 Windows 프로세스 통합 검증은 STEP 18.11에서 실시합니다.

기존 인증 Service의 제한적 호환성 검사:

    python -m unittest discover -s tests -p "test_auth_service.py" -v

작성 환경 결과: Repository 27/27 통과 / AuthService 26/26 통과, 실패/오류/SKIP 0.
전체 테스트 및 실제 GUI 테스트는 이번 단계의 범위에 포함하지 않습니다.
실제 운영 DB를 수정하는 방식의 테스트는 실행하지 마세요.

## 파일 구성

    app/models/auth.py
    app/repositories/admin_repository.py
    tests/test_admin_repository.py
    STEP18_1_README.md
    STEP18_1_TEST_RESULTS.txt
    STEP18_1_AUTH_COMPATIBILITY_RESULTS.txt

추천 커밋:

    feat(auth): extend admin repository for multi-account management
