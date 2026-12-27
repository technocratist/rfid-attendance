# STEP 18.2 — 관리자 계정 등록 Service

## 적용 방법

STEP 18.1까지 적용한 프로젝트 루트에 ZIP 내용을 병합합니다.
기존 운영 DB, cli_config.json, EXE, 가상환경 및 실제 계정 정보를 포함하지 않습니다.
DB 스키마 v1, 공통 DB 연결/WAL 정책, RFID CLI/직원 GUI, 관리자 화면/페이지 전환,
기존 비밀번호 해싱 구현 및 신규 관리자 등록 외 기존 인증 정책은 유지합니다.
신규 패키지를 설치하거나 DB 마이그레이션을 수행하지 않습니다.

## Service 구성 및 역할

STEP 18.1 AdminRepository를 아래 AuthService 등록 API에서 호출합니다.
별도의 로그인 세션을 만들지 않고 기존 AuthService의 세션 검증과 쓰기 트랜잭션을 재사용합니다.

| API | 기능 |
|---|---|
| can_register_first_admin() | 최초 관리자 등록 가능 여부 (UI 힌트, 자체적으로 권한을 부여하지 않음) |
| register_first_admin(username, display_name, password, password_confirmation) | 계정이 전혀 없는 DB에서 최초 활성 관리자 등록 |
| register_additional_admin(username, display_name, password, password_confirmation) | 현재 유효한 로그인 세션의 관리자가 추가 활성 관리자 등록 |
| admin_registration_policy.normalize_username() | 신규 로그인 아이디 검증 및 정규화 |
| admin_registration_policy.normalize_display_name() | 관리자 이름 검증 및 정규화 |
| admin_registration_policy.validate_registration_password() | 기존 비밀번호 정책 및 확인 입력 비교 |

등록 성공 결과는 해시가 없는 AdminAccount 모델입니다.
반환된 계정은 자동 로그인되지 않습니다. 추가 관리자 등록은 기존 관리자의 현재 세션을
새 계정 세션으로 교체하지 않습니다. 호출자가 임의 관리자 ID를 전달하는 API도 제공하지 않습니다.

## 입력 정책

- 아이디: ASCII 영문/숫자로 시작하는 3~32자, 이후 영문/숫자와 . _ - 허용.
  양 끝의 일반 공백만 제거하고 소문자로 저장합니다. 내부 공백, 제어문자, 한글 ID 등은 거부합니다.
  (기존 DB의 UNIQUE COLLATE NOCASE와 일치하도록 신규 ID를 ASCII로 제한합니다.)
  기존 계정 아이디는 변경하지 않습니다.
- 이름: 표시 가능한 문자 1~50자, NFC 정규화 및 양 끝 공백 제거.
  한글/일반 유니코드 이름과 내부 일반 공백을 허용합니다. 제어문자 등은 거부합니다.
- 비밀번호: 기존 password_hasher.validate_new_password 재사용.
  15~128자, 공백만으로 구성 금지, NFC 정규화. 앞뒤 공백을 임의로 제거하지 않으며
  추가 대소문자/숫자/특수문자 조합 강제 규칙은 적용하지 않습니다.
- 비밀번호 확인: 입력 원문이 정확하게 일치해야 합니다(NFC 등가 문자열이라도 원문 불일치면 재입력).
  비밀번호를 오류 메시지, DTO, 감사 로그 또는 파일에 저장하지 않습니다.
- 실제 저장에는 기존 hash_password의 scrypt 인코딩 결과만 사용합니다.
  해싱 규격 개선 및 추가 해시 검증의 상세 단계는 STEP 18.3입니다.

## 최초 등록과 추가 등록의 권한

* 최초 공개 등록은 admin_users에 행이 0개인 경우에만 허용합니다.
  비활성 계정이나 지원하지 않는 기존 해시가 있는 행도 등록 완료/기존 계정으로 보며 자동 삭제하지 않습니다.
  DB 또는 인증 제한 상태에 오류가 있을 때는 허용으로 추정하지 않습니다.
* 최초 등록은 기존 관리자 없이 실행되므로 감사 행은 SYSTEM/CREATE, target_id는 신규 admin_id입니다.
* 추가 등록은 현재 AuthService의 require_session을 통과한 관리자에게만 허용합니다.
  등록의 최종 쓰기 트랜잭션 안에서 세션 동일성, 실제 활성 관리자/해시/지점 및 중복 아이디를 다시 검사합니다.
  이미 로그인한 관리자 ID는 Service 내부에서 가져와 ADMIN/CREATE 감사 행의 actor로 남깁니다.
  미인증, 로그아웃, 비활성화, 비밀번호 교체, 세션 재생성 등의 경우 이전 등록 요청은 차단합니다.
* 키 유도(KDF)는 DB 쓰기 트랜잭션 진입 전에 실행합니다.
  BEGIN IMMEDIATE 이후에는 최초 등록 조건/중복/세션을 다시 검사합니다.
  실제 INSERT의 UNIQUE 제약도 유지하여 사전 검사 이후의 중복 등록을 방지합니다.
* 계정 생성과 기존 audit_logs 기록은 같은 트랜잭션 안에서 저장됩니다.
  실패하면 양쪽 모두 롤백합니다. 감사 기록에 비밀번호 원문/해시 값을 포함하지 않습니다.
* 최초 등록과 추가 등록 결과는 모두 is_active=True입니다.
  계정 삭제, 비활성화 GUI/추가 관리자 관리 화면은 STEP 18.8에서 개발합니다.
* 최초 등록 이후 공개 등록 메서드는 기존 관리자와 로그인 여부에 관계없이 닫힙니다.
  실제 로그인이 필요한 추가 등록 메서드로만 새로운 계정을 생성할 수 있습니다.

## 기존 인증/초기화와 호환되는 과도기 동작

이번 단계는 등록 Service에만 새로운 기능을 연결했습니다.
기존 GUI와 scripts.init_admin 콘솔은 아직 기존 단일 admin 로그인 방식입니다.
새로운 아이디를 실제 운영 DB에 먼저 등록하면 STEP 18.5까지 현재 GUI로는 해당 아이디에 로그인할 수 없습니다.
따라서 서비스 API를 직접 실행해 실제 운영 DB에 새 계정을 만들지 말고 이번 단계에서는 임시 테스트 DB만 사용합니다.
STEP 18.4에서 회원가입 화면, STEP 18.5에서 아이디/비밀번호 로그인 화면과 연동합니다.

기존 운영자 콘솔 초기화(check_initializable/initialize)는 유지합니다.
이 경로는 기존 비활성 비표준 해시의 테스트/구형 행을 보존하면서 admin 계정을 생성할 수 있었던
기존 호환 동작을 유지합니다(공개 회원가입에는 적용하지 않습니다).
지원되는 해시가 있는 관리자 계정은 비활성이어도 기존 콘솔 신규 초기화를 차단하여
신규 가입 이후 다른 admin 계정을 다시 초기화하는 우회를 막습니다.
기존 admin 행이나 활성 계정이 있는 경우도 종전과 동일하게 초기화를 차단합니다.
어떤 기존 계정도 삭제하거나 덮어쓰지 않습니다.

## 테스트

프로젝트 루트의 기존 가상환경에서 실행:

    python -m unittest discover -s tests -p "test_admin_registration.py" -v

신규 29개 테스트:
- 입력 정책, 필수 입력, 비밀번호 및 확인 일치, 신규 ID 정규화
- 최초 회원가입, 최초 등록 자동 로그인 금지, 기존 등록 차단, 비활성/구형 계정 처리
- 추가 계정 세션 요구, 정당한 감사 actor, 영문 대소문자 중복/비활성 ID 재사용 차단
- preflight와 최종 쓰기 사이의 경쟁 요청(독립 연결로 결정적인 순서 재현)
- 해싱 중 계정 비활성화/비밀번호 변경/로그아웃 후 재로그인 차단
- 감사 INSERT 실패 롤백, 해시 오류, 비정상 스키마/지점/인증 제한 상태, DB 불변성
- 등록 응답에 해시 미포함, 감사 로그에 비밀번호/해시 미포함

기존 모듈에 대한 제한적 호환성 검사:

    python -m unittest discover -s tests -p "test_admin_repository.py" -v
    python -m unittest discover -s tests -p "test_auth_service.py" -v

작성 환경 결과: 신규 등록 29/29, 기존 Repository 27/27, 기존 AuthService 26/26 통과.
총 82 테스트, 실패/오류/SKIP 0.
모든 DB 테스트는 TemporaryDirectory와 기존 schema_v1.sql을 사용합니다.
경쟁 조건 테스트는 별도 서비스/연결로 KDF 사이의 변경을 결정적으로 재현하고,
동시 실행/GUI/Windows 하드웨어 전체 검증은 STEP 18.11에서 진행합니다.
전체 회귀 테스트는 이번에 실행하지 않았습니다.

## 파일 구성

    app/models/auth.py
    app/services/admin_registration_policy.py
    app/services/auth_service.py
    tests/test_admin_registration.py
    STEP18_2_README.md
    STEP18_2_TEST_RESULTS.txt
    STEP18_2_COMPATIBILITY_RESULTS.txt

추천 커밋:

    feat(auth): implement administrator registration service and validation
