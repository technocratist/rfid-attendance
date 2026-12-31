# STEP20.15 Hotfix 3 — 카드 회귀 테스트 GUI 객체 수거 격리

## 관찰된 현상
- Hotfix 2 적용 후 원본 동시 등록/배정 테스트를 포함한 단독 테스트는 전부 통과하고 전체 카드 회귀에서만 반복 실패(사용자 확인).
- 전체 테스트 오류: auth_db_stage=write_gate; reason=timeout; elapsed_ms=8002.
- 이는 다른 스레드가 관리 쓰기 게이트를 보유한 동안 8초가 경과한 것이며, 게이트 보유 스레드가 어느 함수에서 지연되었는지는 기존 로그로 확정할 수 없다.

## 확인된 메커니즘(통제 실험, Linux)
실제 Tcl 인터프리터를 메인 스레드에서 유지한 상태로 Tkinter StringVar 9개를 순환 참조에 포함시켜 수거 대상 객체를 만들었다. 자동 GC를 끈 뒤 인위적으로 작업 스레드에서 GC를 유발하는 실험이다. 이는 원본 Windows 회귀 환경을 그대로 재현한 것이 아니다.
- 수정 전: 작업 스레드의 GC 약 9.028초, RuntimeError(main thread is not in main loop) 9건, 경쟁 스레드 write_gate timeout 8000ms.
- 메인 스레드의 사전 GC: 약 0.002초, 이후 작업 스레드 정상 실행 및 경쟁 스레드 게이트 취득.
- 추가로 원본 동시 등록/배정 테스트 메서드 본문을 실제 v8 DB 및 STEP20.15 카드 서비스의 독립 fixture에서 실행하고, 첫 쓰기 연결 진입 중 작업 스레드 GC를 인위적으로 유발했다. 이전 메서드는 아래 예외로 실패했고 패치된 메서드는 동일 조건에서 등록·배정 및 무결성 검증 통과:
  auth_db_stage=write_gate; reason=timeout; elapsed_ms=8000.
- Windows 실환경에서 같은 GC 메커니즘이 발생했는지는 아직 미확인. 아래 진단기로 확인할 수 있다.

## 적용 방법
Hotfix 2가 적용된 프로젝트에 기존 tests/test_admin_card_state_integrity.py를 백업하고 이 ZIP을 프로젝트 루트에 풀어 덮어쓴다.
- 수정 대상: tests/test_admin_card_state_integrity.py. import gc 추가, 3개의 ThreadPoolExecutor 진입 직전에 메인 테스트 스레드에서 gc.collect()를 실행.
- 원래 Barrier(2), ThreadPoolExecutor(max_workers=2), 등록/배정/대체 로직, 예외 종류와 모든 기존 성공 조건은 그대로이다.
- GC를 끄거나 테스트를 스킵하지 않는다. 앱 코드, DB, 트랜잭션 대기 시간, 기존 UID 보안 정책 및 Hotfix 2 수정 없음. 전체 카드 테스트 개수 106 유지 예상.
- 이전 20.11~20.13 cleanup hotfix의 root 중복 destroy 수정도 보존했다. 기존 파일에 사용자 별도 수정이 있으면 덮어쓰기 대신 import gc 및 세 ThreadPoolExecutor 진입 직전 gc.collect()만 병합한다.

## 검증
```
python -m unittest discover -s tests -p "test_admin_*card*.py" -v
```
원래 단독 실행이 통과하는 상황이므로 단독만 반복하는 것이 아니라 전체 카드 회귀 PASS를 확인한다. 가능하다면 연속 2회 확인한다.
실패 시:
```
python -m scripts.diagnose_admin_card_contention
```
프로젝트 루트에 생성되는 rfid_card_contention.log를 제공한다. 원래 테스트 결과 및 두 작업의 예외, GC 활동, 2초 간격 호출 스택을 기록한다. 로그에 표시되는 "Timeout (0:00:02)!"는 스택 스냅샷 출력용 타이머 메시지이며 새로운 테스트 제한시간이 아니다. 로그에 함수명과 소스 파일 로컬 경로가 포함될 수 있으므로 필요하면 사용자 이름 등 경로 일부를 가리고 공유한다.

## 원본 테스트 변경 전 A/B 진단 (선택)
ZIP 중 scripts/diagnose_admin_card_contention.py만 먼저 설치하고 원본 tests 파일은 유지한다.
```
python -m scripts.diagnose_admin_card_contention
python -m scripts.diagnose_admin_card_contention --collect-main-before-target
```
두 번째 실행은 원본 실패 테스트 시작 직전에만 메인 스레드에서 GC를 수행한다. 각기 다른 로그를 만든다. 진단 코드 자체가 스레드 스케줄링을 바꿀 수 있으므로 통과 여부만으로 절대적인 인과관계를 주장하지 않는다.
테스트 전체 실패가 계속되면 timeout을 다시 늘리거나 운영 SQLite 파일을 삭제하는 대신 호출 스택 및 양쪽 작업의 오류를 분석한다.
