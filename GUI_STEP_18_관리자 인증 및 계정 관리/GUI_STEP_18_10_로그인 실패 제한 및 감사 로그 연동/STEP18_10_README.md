# STEP 18.10 — 로그인 실패 제한 및 감사 로그 연동

## 적용 대상과 주의 사항

STEP 18.8.1 WINDOWS GUI FIX(18.9 세션 관리까지 통합된 소스) 적용 완료 프로젝트에만
적용합니다. ZIP은 변경 파일만 포함합니다. 사용자가 로컬에서 별도로 수정한 파일은
동봉한 STEP18_10_FROM_STEP18_8_1_FIX.patch와 비교해 병합하세요.
기존 admin_accounts_view.py 및 test_admin_account_management.py는 변경하지 않습니다.
이전 18.8, 18.9 ZIP을 다시 덮어쓰지 않습니다.

## 정책

- 기존 공통(DB 하나 기준) 로그인 실패 제한 5회, 잠금 300초 유지.
- 최고 관리자/일반 관리자 및 미등록/비활성/논리 삭제 계정 시도도 공통 실패 카운터를 사용.
- 비밀번호 변경 과정에서 기존 비밀번호 검증 실패도 기존 정책대로 같은 카운터에 합산.
- 이미 잠긴 상태에서 다시 시도하면 KDF 실행 없이 차단. 기존 잠금 종료 시간 연장 없음.
- 잠금 종료 이후 시도는 정상적인 새 인증 검증 수행. 올바른 로그인은 실패 상태 초기화.
- 기존 app_settings의 auth:admin:throttle 설정에 실패 횟수 및 만료 UTC Unix seconds가 저장됨.
  여러 서비스 인스턴스와 재실행 후에도 같은 DB의 잠금 상태 공유.
- 잠금은 신규 로그인 및 비밀번호 변경 검증 제한이며, 이미 유효한 세션의 일반 업무를
  즉시 전부 중단시키는 정책은 아님. 세션 자체 검증과 유휴 만료는 기존 18.9 유지.
- 프로세스 로컬 세션 시간은 기존 monotonic 방식, 잠금은 DB에 지속되는 벽시계 기준 만료.
  시스템 시계 변경에 대한 별도 보호 정책은 기존 구현 범위와 동일.

## 감사 이벤트
기존 audit_logs의 action, target_table, target_id, reason, after_json을 사용.
새 테이블, 컬럼, DB 마이그레이션 없음. target_table='admin_auth'는 실제 새 테이블명이
아니라 인증 이벤트의 논리적 분류명이다. 기존 admin_users 감사 로그는 그대로 유지.
계정 상태 변경의 revision 조회는 admin_users UPDATE만 대상으로 하므로 로그인 이력은
다른 유효한 세션을 잘못 무효화하지 않는다.

| action | 기록 시점 |
|---|---|
| LOGIN_SUCCESS | v2 인증 성공 및 로그인 트랜잭션 커밋 |
| LOGIN_FAILED | 잘못된 인증 시도 및 실패 횟수 증가 (5번째 포함) |
| LOGIN_LOCKED | 실패 제한 도달 시 1건 추가 |
| LOGIN_BLOCKED | 잠금 중 로그인 차단 |
| PASSWORD_VERIFY_FAILED | 기존 비밀번호 검증 실패 |
| PASSWORD_VERIFY_BLOCKED | 잠금 중 비밀번호 변경 검증 차단 |
| LOGOUT | 수동 로그아웃, 정상 종료, 재로그인, 비밀번호 변경 후 종료 |
| SESSION_EXPIRED | 유휴 시간 만료 |
| SESSION_REVOKED | 계정 변경 또는 인증 오류에 의한 세션 무효화 |

- actor_type=ADMIN: 인증 성공, 유효 계정의 수동/정상 종료 등.
- actor_type=SYSTEM: 인증 실패·잠금·자동 만료·권한 상태 변경에 따른 강제 종료 등.
  실패 대상의 계정이 실제 관리자여도 그 관리자 자신이 작업한 것은 아님.
- target_id: DB에 이미 존재하는 관리자 ID(삭제된 계정 포함); 존재하지 않거나
  잘못된 입력은 UNKNOWN_ACCOUNT로 기록. 입력한 임의 문자열, 평문 비밀번호, Salt,
  해시, DB 오류 원문은 기록하지 않음.
- after_json의 session_id는 로그 연결용 무작위 UUID. 인증 토큰이 아니며 로그인에
  사용할 수 없음. 로그인 실패 기록에는 source/failures/locked_until만 저장.
- v2에서 인증 시도와 감사 로그는 동일 write transaction. 실패하면 두 변경을 롤백하고
  인증을 차단하여 잘못된 성공을 표시하지 않음. DB 장애 중 실패 누적/감사 기록이
  저장되지 않을 수 있음. DB 정상화 이후의 이전 커밋 상태를 사용.
- 로그아웃은 메모리 세션을 먼저 없애며, 이미 끝난 세션의 중복 로그는 작성하지 않음.
  보호 DB 트랜잭션 내부에서 만료될 경우 해당 연결이 닫힌 후 별도 감사 로그를 작성.
  저장 실패 시 세션을 부활시키지 않고 AUTH_AUDIT_WRITE_FAILED 경고를 출력.
  로그인 화면 복귀 시 사용자에게도 감사 로그 저장 실패 안내를 표시.
  강제 프로세스 종료·전원 장애·DB 지속 장애에서는 종료 로그가 누락될 수 있으며
  무리한 재시도나 거짓 로그는 남기지 않음.
- 운영 관리자 GUI는 18.8.1부터 v2만 지원. 기존 v1 유지보수 AuthService API는
  호환성 때문에 이번 인증 이벤트 추가 대상이 아님. v1의 기존 계정 변경 로그는 유지.
- 직원용 RFID CLI/GUI, 출퇴근 Service·Repository, 백업, 운영 DB 및 테스트 DB 수정 없음.
  적용 시 사용자가 이미 v2로 마이그레이션한 테스트 DB만 사용.

## 변경 파일
- app/models/auth.py: 비밀이 아닌 인증 감사 세션 식별값.
- app/services/auth_audit.py: 신규 이벤트 기록, 보안 필드 제한 및 종료 감사 처리.
- app/services/auth_service.py: 기존 잠금/인증과 감사 연동, 종료 시점·트랜잭션 정리.
- app/gui/auth_controller.py: 로그아웃 사유 및 기록 실패 안내.
- app/gui/bootstrap.py: 정상 프로그램 종료 사유 및 CLI 도움말 갱신.
- tests/test_admin_auth_audit.py: 임시 v2 DB 기반 전용 테스트 18개.

## 테스트 환경 및 적용
프로젝트 루트에서 관리자 GUI를 정상 종료한 상태에서 패치를 적용한다.
기존 v2인 $testDb로 진행하며 실제 운영 DB에는 테스트 시도를 하지 않는다.
`$testDb`가 비어 있으면 기존 테스트 DB 전체 경로를 지정할 것.

```powershell
python -m unittest discover -s tests -p "test_admin_auth_audit.py" -v
python -m unittest discover -s tests -p "test_admin_roles_v2.py" -v
python -m unittest discover -s tests -p "test_admin_idle_session.py" -v
python -m scripts.run_admin_gui_tests --require-gui
python -m unittest discover -s tests -v
```

Windows GUI 수동 테스트 (테스트 DB, admin = 기존 최고 관리자):
```powershell
python admin_gui.py --db "$testDb" --branch-code BR --idle-timeout-seconds 10
```

1. 정상 로그인 후 수동 로그아웃. LOGIN_SUCCESS와 LOGOUT 확인.
2. 정상 로그인 후 10초 미사용. SESSION_EXPIRED 확인.
3. 미등록 또는 일반 관리자 계정의 잘못된 비밀번호로 연속 5회 시도.
   1~4회 로그인 실패, 5회 시 LOGIN_FAILED 및 LOGIN_LOCKED.
4. 잠금 중 최고 관리자 계정의 올바른 비밀번호로도 로그인 차단 확인.
5. GUI 정상 종료 및 재실행 후 잠금 지속 확인. LOGIN_BLOCKED 기록 확인.
6. 최초 잠금 이후 300초가 지난 뒤 올바른 최고 관리자 로그인. 실패 상태 초기화.
7. 최고 관리자 로그인 후 임시 일반 관리자 추가 등록/활성화/비활성화/논리적 삭제.
   기존 admin_users 감사 로그와 새로운 admin_auth 로그가 함께 남는지 확인.
8. 정상 로그인 후 비밀번호 변경 시도 시 잘못된 기존 비밀번호를 한 번 입력하여
   PASSWORD_VERIFY_FAILED를 확인. 필요할 경우 실제 변경 및 로그아웃도 테스트.
9. 일반 관리자 로그인 세션을 별도 최고 관리자 GUI에서 비활성화하거나 삭제한 후
   기존 세션이 정상적으로 차단되고 SESSION_REVOKED가 기록되는지 확인.

테스트 후 일시 잠금이 남아 있다면 표시된 만료 시간까지 기다린다. DB를 직접
수정해 잠금을 제거하지 말 것.

기존 감사 로그 조회 스크립트(읽기 전용):
```powershell
python -m scripts.inspect_audit_logs --db "$testDb" --branch-code BR --table admin_auth --details
python -m scripts.inspect_audit_logs --db "$testDb" --branch-code BR --table admin_auth --action LOGIN_FAILED --details
python -m scripts.inspect_audit_logs --db "$testDb" --branch-code BR --table admin_users --details
```
조회 스크립트는 로컬 DB 파일 접근 권한을 전제로 하는 운영자 진단 도구임.
관리자 감사 로그 조회 GUI는 예정대로 STEP 26.3에서 구현한다.

## 커밋
```powershell
git commit -m "feat(auth): audit login attempts, lockouts and session termination"
```

## 검증 범위
이 작업 환경에서는 실제 그래픽 디스플레이가 없으므로 실제 Tk 창을 열어야 하는
테스트를 건너뜁니다. Windows --require-gui 및 위 수동 확인이 최종 승인 조건입니다.

| 테스트 | 실행 | 성공 | 실패·오류 | Skip |
|---|---:|---:|---:|---:|
| STEP 18.10 전용 | 18 | 18 | 0 | 0 |
| 기존 STEP 18.8.1 | 20 | 19 | 0 | 1 |
| 관리자 GUI 통합 | 488 | 407 | 0 | 81 |
| 기존 인증 Service | 26 | 26 | 0 | 0 |
| 비밀번호 해싱 | 24 | 24 | 0 | 0 |
| 감사 로그 공통 | 23 | 23 | 0 | 0 |

통합 테스트는 248.258초 소요. 별도 읽기 전용 감사 로그 조회 스모크 테스트도 PASS.
전체 RFID 프로젝트 테스트는 이번 단계에서 별도로 재실행하지 않았음.
