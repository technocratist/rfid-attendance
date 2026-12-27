# STEP 18.3 — 비밀번호 해싱 및 검증 기능

## 적용 방법

STEP 18.2까지 적용한 프로젝트 루트에 ZIP 내용을 병합합니다.
기존 password_hasher.py를 교체하고 전용 테스트를 추가합니다.
기존 DB, 설정 파일, EXE, 가상환경, 실제 계정 정보는 ZIP에 포함되지 않습니다.
추가 패키지 설치, 스키마 변경, 비밀번호 재설정 또는 DB 마이그레이션은 필요하지 않습니다.

## 비밀번호 저장 방식

기존 scrypt-v1 형식과 파라미터를 유지합니다. Python 표준 라이브러리만 사용합니다.

| 항목 | 설정 |
|---|---|
| Key derivation | hashlib.scrypt |
| Salt | secrets.token_bytes(16), 신규 해싱마다 새 난수 |
| N / r / p | 32768 / 8 / 3 |
| maxmem | 64 MiB (KDF 호출의 메모리 한도, 전체 프로세스 메모리 한도가 아님) |
| Derived key | 32 bytes |
| 비밀번호 정책 | 기존 15~128자, NFC 정규화, 공백만으로 구성 금지 |
| 해시 비교 | hmac.compare_digest, 고정 길이 bytes |
| 저장 형식 | scrypt-v1$32768$8$3$<salt 32자리 소문자 hex>$<digest 64자리 소문자 hex> |

저장 문자열 총 길이는 117자입니다. Salt는 비밀 키가 아니며 해시와 함께 저장됩니다.
해시는 복호화하는 암호문이 아닙니다. 로그인 입력과 저장된 Salt로 해시를 다시 계산합니다.
동일한 비밀번호를 설정하더라도 매번 새로운 난수 Salt를 생성하므로 일반적으로 다른 저장값이 만들어집니다.
기존 형식의 비용값은 식별자입니다. DB에서 읽은 임의 N/r/p를 KDF 실행 파라미터로 사용하지 않습니다.
비밀번호 대소문자와 앞뒤 공백을 임의 변경하지 않습니다.

OWASP가 제시한 scrypt 설정 조합 중 N=2^15, r=8, p=3을 유지합니다.
Argon2id가 우선 권고되지만 이 프로젝트는 기존 계정과의 호환, 표준 라이브러리 사용 및 EXE 의존성 유지가
필요하므로 이번 단계에서는 알고리즘/형식 전환을 하지 않습니다.
Python의 scrypt 지원(OpenSSL)이 필요하며 이용할 수 없을 때 더 약한 방식으로 대체하지 않습니다.

## 모듈 API

- validate_new_password(value): 기존 정책 및 NFC 정규화 검사.
- hash_password(value): 정책 검사, 안전한 난수 Salt 생성, scrypt 유도 및 저장용 문자열 반환.
- check_hash_format(encoded): 길이, 버전, 비용 식별자, 구분자 및 정규화된 소문자 hex 검증.
  해시 형식의 유효성만 검사하며 특정 비밀번호에 대응하는지는 확인하지 않습니다.
- verify_password(value, encoded): 저장 형식을 검증한 뒤 동일 비용 및 저장 Salt로 유도하여 비교.
  잘못된 비밀번호/정책에 맞지 않는 입력이면 False를 반환.
  손상되거나 알 수 없는 저장 형식 또는 난수/KDF/비교 엔진 장애는 AuthUnavailable로 구분합니다.

## Service / Repository 연동

STEP 18.1 AdminRepository와 STEP 18.2 AuthService의 공개 API 및 연결 방식 그대로 사용합니다.
회원가입 및 비밀번호 변경 시 기존 Service가 hash_password의 결과만 Repository에 전달합니다.
Repository는 check_hash_format을 사용해 평문 또는 형식이 잘못된 값을 저장하기 전에 차단합니다.
해싱 장애 시 신규 계정 및 회원가입 감사 로그를 저장하지 않으며 기반 인증 오류를 정상 로그인으로 처리하지 않습니다.
기존 로그인/비밀번호 변경 및 감사 로그에서 비밀번호 원문과 해시를 노출하지 않는지 테스트합니다.
지원하지 않는 기존 해시는 자동 변경/삭제하지 않으며 운영자 확인 대상으로 처리합니다.

해싱 중 비밀번호는 메모리에 잠시 존재합니다. 이 정책은 앱에서 제공하는 정상 저장 경로에 적용되며,
직접 SQL 실행이나 외부 DB 조작, 메모리 덤프, 운영체제 수준의 접근까지 차단하는 기능은 아닙니다.
DB 및 백업 파일의 접근 권한은 별도로 관리해야 합니다.

## 테스트

프로젝트 루트의 기존 가상환경에서 실행:

    python -m unittest discover -s tests -p "test_password_hasher.py" -v

신규 전용 테스트 24개:
- 기존 STEP 18.2 고정 해시 벡터 검증, 표준 라이브러리 결과와 독립 비교
- Salt 생성 및 길이, 동일 비밀번호 재설정 시 새 Salt 생성
- 정규 저장 형식, 임의 비용값/길이/버전/평문 거부
- 올바른 비밀번호/오류 비밀번호, 유니코드 및 공백 정책
- 고정 길이 bytes 비교 및 해싱·난수 장애의 안전한 오류 처리
- 임시 DB 실제 회원가입, 로그인, 비밀번호 변경 및 기존 계정 호환
- Repository 평문 저장 차단, 오류 발생 시 계정/감사 로그 불변성
- 비밀번호/해시가 공개 계정 모델 및 감사 로그에 포함되지 않는지 확인

기존 모듈 호환성 테스트:

    python -m unittest discover -s tests -p "test_admin_registration.py" -v
    python -m unittest discover -s tests -p "test_admin_repository.py" -v
    python -m unittest discover -s tests -p "test_auth_service.py" -v

운영 DB 대신 테스트용 임시 DB를 사용합니다.
전체 회귀 테스트 및 Windows/Tkinter/EXE 실기 검증은 이번 단계에서 수행하지 않았습니다.
STEP 18.4 회원가입 화면, STEP 18.5 로그인 화면, STEP 18.10 로그인 실패 제한 검증 등은 이후 단계에서 개발합니다.

## 파일 구성

    app/infrastructure/password_hasher.py
    tests/test_password_hasher.py
    STEP18_3_README.md
    STEP18_3_TEST_RESULTS.txt
    STEP18_3_COMPATIBILITY_RESULTS.txt

## 참고 문서

- OWASP Password Storage Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html
- Python hashlib.scrypt: https://docs.python.org/3/library/hashlib.html#hashlib.scrypt
- Python hmac.compare_digest: https://docs.python.org/3/library/hmac.html#hmac.compare_digest

추천 커밋:

    feat(auth): harden scrypt password hashing and verification
