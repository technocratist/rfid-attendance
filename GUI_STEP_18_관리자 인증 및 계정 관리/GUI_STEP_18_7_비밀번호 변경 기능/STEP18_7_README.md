# STEP 18.7 — 관리자 비밀번호 변경

## 1. 적용 방법

STEP 18.6까지 반영한 프로젝트 루트에 ZIP의 폴더 구조 그대로 덮어씁니다.
이 ZIP은 해당 단계 변경 소스와 테스트 및 문서만 포함합니다.

- 기존 SQLite 스키마 v1.0 그대로 사용
- `admin_users`, `audit_logs`, `app_settings` 기존 테이블 사용
- 기존 관리자 계정, 해시 형식, 로그인 방식 및 직원용 RFID CLI/GUI 유지
- DB 파일 교체, 재초기화, DB 마이그레이션 및 외부 패키지 설치 불필요

## 2. 변경 파일

| 파일 | 변경 내용 |
| --- | --- |
| app/services/auth_service.py | 현재 비밀번호 검증, 확인값/정책 검증, 쓰기 잠금 외부 KDF, 쓰기 트랜잭션에서 동일 세션·해시·실패 제한 재검증, 감사 로그와 해시 및 실패 횟수 초기화 원자적 커밋 |
| app/services/admin_session_access.py | 화면의 로그인 세션에 비밀번호 변경 요청과 확인값 결합 |
| app/gui/auth_controller.py | 세션 및 다이얼로그 토큰 확인, 입력 검증 결과 표시, 변경 성공/불확실한 오류 시 로그인 화면 복귀 |
| app/gui/auth_views.py | 기존 비밀번호 변경 모달 개선(세 입력칸, 표시/숨김, 필드 오류, Enter/Esc, 취소, 중복 제출 방지, 입력 초기화) |
| tests/test_admin_password_change.py | 전용 Service/Controller/GUI 테스트 |
| tests/test_admin_session.py | 이전 로그인 콜백 테스트에 새 비밀번호 확인 인자 추가 |

## 3. 비밀번호 변경 절차

1. 관리자 로그인 후 상단의 **비밀번호 변경** 클릭.
2. 현재 비밀번호, 새 비밀번호, 새 비밀번호 확인 입력.
3. 변경 버튼 클릭:
   - 인증 세션 및 해당 다이얼로그 확인.
   - 새 비밀번호 형식과 확인값을 Service에서 검증.
   - DB의 현재 활성 계정 및 기존 로그인 세션/해시 검증.
   - 기존 실패 횟수 및 잠금 확인.
   - 쓰기 잠금 외부에서 현재 비밀번호 해시 확인. 올바른 현재 비밀번호이고 새 비밀번호가 현재와 다른 경우에만 새 salt 및 해시 생성.
   - BEGIN IMMEDIATE 안에서 동일 계정, 동일 세션, 동일 해시와 실패 제한 재확인.
   - 기존 Repository의 조건부 UPDATE로 해시와 updated_at만 갱신.
   - 기존 AuditService로 감사 이력 기록, 실패 제한 초기화 및 단일 트랜잭션 커밋.
4. 성공 시 현재 관리자 세션 및 화면과 다이얼로그를 폐기하고 로그인 화면 복귀.
5. 새 비밀번호로 다시 로그인. 같은 계정의 다른 GUI 세션은 기존 STEP 18.6의 화면 접근/탐색/5초 주기 유효성 확인에서 무효화됩니다. 다른 계정의 세션은 유지합니다.

DB 오류/경합/감사 로그 오류로 결과가 불확실하면 성공을 표시하지 않으며 재로그인을 요구합니다.
감사 로그 또는 실패 제한 초기화 저장에 실패하면 해시 갱신과 감사 로그를 함께 롤백합니다.
아예 DB 커밋 결과를 확인할 수 없는 경우에는 예전/새 비밀번호 중 무엇이 유효한지 단정하지 않고 재로그인을 요구합니다.

### 유지한 비밀번호 정책

- 15~128자 (Unicode 문자 수 기준, 기존 NFC 정규화 정책 및 길이 제한 유지)
- 공백만으로 된 비밀번호 불가, 현재 비밀번호와 동일한 비밀번호 불가 (NFC 정규화 후 비교)
- 확인란은 새 비밀번호 입력과 정확히 일치해야 함
- 대소문자 및 앞뒤 공백을 임의로 변환/제거하지 않음
- 기존 STEP 18.3의 scrypt-v1(N=32768, r=8, p=3), 암호학적 난수 salt 16 bytes, 32 bytes digest 유지
- 기존 전역 로그인 실패 제한(연속 5회, 300초 잠금)과 비밀번호 변경 시 현재 비밀번호 실패 카운터 공유
- 빈 현재 비밀번호는 GUI에서 입력 오류로 표시하여 불필요한 실패 횟수 증가를 방지
- 정책/확인 오류, 잠금 상태에서는 새 해시 생성하지 않음. 이미 확인된 동일 비밀번호도 재해싱하지 않음
- 성공 후 실패 제한 초기화. 잘못된 비밀번호의 실패 횟수 기록은 커밋 후 검증 오류로 보고
- 이미 로그인한 세션 자체의 유휴 만료 및 로그인 성공/실패 감사 로그 확대는 각각 STEP 18.9 및 STEP 18.10 범위

현재 비밀번호와 새 비밀번호의 KDF는 쓰기 트랜잭션 외부에서 수행하므로 해당 연산 때문에
직원 RFID 기록용 SQLite 쓰기 잠금이 장시간 유지되지 않도록 구성했습니다.
Tk 이벤트 루프에서는 동기 실행이므로 해싱/DB 대기 중 GUI 응답은 잠시 지연될 수 있습니다.

### 감사 로그에 남기는 내용

| 기존 컬럼 | 값 |
| --- | --- |
| branch_id | 로그인 관리자 작업 지점 |
| actor_type | ADMIN |
| admin_id | 요청을 실행한 관리자 내부 ID |
| target_table | admin_users |
| target_id | 변경 대상(자기 자신의 관리자 ID) |
| action | UPDATE |
| reason | 관리자 비밀번호 변경 |
| before_json / after_json | 기존 감사 allowlist에 따른 활성 상태와 변경 필드명 password_hash |
| created_at | DB 감사 로그 기록 시각 |

평문 비밀번호, 이전/새 비밀번호 해시, salt 및 digest 값은 감사 로그와 GUI 오류에 노출하지 않습니다.
기존 감사 로그 시스템은 변경된 필드명만 기록합니다. 비밀번호 복구나 과거 비밀번호 이력 보관 기능은 추가하지 않습니다.
시간 필드는 SQLite의 기존 unixepoch()를 사용합니다.

## 4. 화면 동작

- 세 입력칸 모두 기본 마스킹.
- **비밀번호 표시** 체크박스는 해당 모달에서만 표시/숨김.
- 일반 복사/잘라내기 동작과 선택값 내보내기 차단, 붙여넣기 허용.
- Enter로 제출, Esc/취소/창 닫기로 취소.
- 저장 중 버튼 및 표시 체크박스 비활성화.
- 제출 즉시 모든 입력값 삭제 및 재마스킹; 정책 오류 시 캡처된 안전한 오류 객체로 해당 입력칸 표시.
- 모달 닫기/세션 폐기 시 값 초기화.
- 창 삭제 후에는 해당 모달에 접근하지 않음. 예외/응답 불명확 시 성공 표시하지 않고 재로그인 안내.

입력 초기화는 GUI 위젯 상태의 삭제를 의미하며 Python/Tk 메모리의 완전한 zeroization을 보장하지 않습니다.
OS 또는 DB 파일 자체에 직접 접근할 수 있는 운영자에 대한 별도 파일 권한 관리는 여전히 필요합니다.

## 5. 기존 Service API 호환

기존의 인증된 Python 호출:

```python
auth.change_password(current_password, new_password)
```

은 계속 동작합니다. GUI는 독립 입력된 확인값을 반드시 함께 전달합니다.

```python
access.change_password(current_password, new_password, new_password_confirmation)
```

인증 및 스키마 검증, 현재 비밀번호 검사, 동일 비밀번호 거부 및 변경 후 세션 폐기는 두 API 경로에 모두 적용됩니다.
현재 로그인 관리자만 비밀번호를 바꿀 수 있으며, 다른 사람의 비밀번호 재설정/분실 복구는 이번 범위가 아닙니다.

## 6. 테스트 방법 (Windows PowerShell, 프로젝트 루트)

STEP 18.7 전용:

```powershell
python -m unittest discover -s tests -p "test_admin_password_change.py" -v
```

기존 인증 및 해싱 회귀:

```powershell
python -m unittest discover -s tests -p "test_auth_service.py" -v
python -m unittest discover -s tests -p "test_password_hasher.py" -v
```

관리자 GUI 통합 (skip을 허용하지 않는 Windows 실화면 검증):

```powershell
python -m scripts.run_admin_gui_tests --require-gui
```

전체 테스트:

```powershell
python -m unittest discover -s tests -v
```

### 수동 검증

**운영 DB가 아닌 STEP 18.4~18.6에서 생성한 테스트 DB**를 사용합니다.
`$testDb`는 해당 DB의 실제 경로를 담은 PowerShell 변수입니다.

```powershell
python admin_gui.py --db "$testDb" --branch-code BR
```

| 시나리오 | 예상 결과 |
| --- | --- |
| 현재 비밀번호 오류 | 변경 거부, 실패 카운터 증가, 기존 계정 유지 |
| 새 비밀번호 15자 미만/공백만/129자 이상 | 변경 거부, 기존 해시 유지 |
| 새 비밀번호 확인 불일치 | 변경 거부, 기존 해시 유지 |
| 현재 비밀번호와 동일한 새 비밀번호 | 변경 거부 |
| 새 비밀번호 정확히 입력 후 변경 | 성공 메시지, 로그인 화면으로 복귀 |
| 이전 비밀번호로 로그인 | 실패 |
| 새 비밀번호로 로그인 | 정상 |
| 같은 계정으로 두 관리자 GUI에서 로그인 후 한쪽에서 변경 | 다른 창의 현재 세션도 다음 유효성 확인에서 폐기 |
| 취소 또는 Esc | 저장 없이 모달 종료 |
| 입력칸 표시/숨김 | 기본 마스킹, 선택으로 표시/숨김, 제출 시 초기화 |

### 검증 환경 및 결과

Linux/headless, Python 3.12.16, SQLite 3.55.0:

| 실행 | 결과 |
| --- | --- |
| STEP 18.7 전용 | 31건: 29 통과, 실제 Tk 2 Skip, 실패/오류 0 |
| 기존 인증 Service | 26건 전부 통과 |
| 기존 해싱 | 24건 전부 통과 |
| 전체 unittest discover | 868건 집계: 778 통과, 88 Skip, 1 Failure, 1 Error |

전체 테스트의 두 문제는 기존 CLI 의존성 Rich 미설치로 발생했습니다.
STEP 18.6 원본에서 같은 두 테스트를 재실행해 동일 오류를 재현했으며,
현재 환경에서는 지정된 Rich 패키지를 설치하지 못했습니다. 실제 Windows의 CLI 환경에 이미
Rich가 설치되어 있다면 새 패키지는 필요하지 않습니다. 만약 설치되어 있지 않다면 기존 요구사항을
다음과 같이 설치하십시오.

```powershell
python -m pip install -r requirements-step16.1.txt
```

테스트 결과 원문 및 STEP 18.6 재현 결과는 첨부 STEP18_7_TEST_RESULTS.txt 참고.
Windows 환경의 실제 GUI, 장치 및 플랫폼별 검증은 사용자 측에서 최종 확인해야 합니다.

## 7. 커밋

```text
feat(auth): harden password change and atomic audit logging
```
