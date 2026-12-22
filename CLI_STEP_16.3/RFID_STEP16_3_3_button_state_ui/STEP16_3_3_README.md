# STEP 16.3.3 — 출퇴근 버튼 상태 관리 및 UI/UX 개선

STEP 16.3.2에 적용하는 증분 패치입니다. 기존 CLI, 공통 AttendanceService,
Repository, SQLite 스키마와 관리자 GUI는 변경하지 않았습니다. GUI는
아직 화면 테스트 모드이며 실제 출퇴근 및 RFID 입력은 다음 단계입니다.

## 적용 및 실행

프로젝트 루트에 ZIP을 풀어 신규 파일을 추가하고 수정 파일을 덮어씁니다.
로컬에서 따로 수정한 파일은 diff를 먼저 확인하십시오. 운영 DB 초기화
또는 마이그레이션은 필요하지 않습니다.

```powershell
.\.venv\Scripts\python.exe attendance_gui.py
```

비프음 없이 확인하려면:

```powershell
.\.venv\Scripts\python.exe attendance_gui.py --no-sound
```

## UI 및 동작

- Canvas 기반 둥근 모서리, 마우스 호버, 눌림 및 선택 테두리.
- 출근 초록색 / 퇴근 파란색. 선택 시 어두운 배경, 강조 테두리 및
  "카드를 태그해주세요" 문구. 창 크기 및 DPI에 맞춘 대형 글자
  (일반 32~64pt 목표, 화면 잘림 방지를 위해 작은 창/고배율에서는
  필요 시 18pt까지 축소).
- 같은 버튼을 다시 누르면 선택 취소, 다른 버튼은 이전 선택을 대체.
- 기본 선택 시간 10초. monotonic 시간으로 판단하며 실제 타이머
  콜백이 지연되어도 만료된 선택은 처리되지 않습니다.
- 다른 앱으로 포커스 이동, 창 최소화/숨김, Escape 시 선택 취소.
  같은 창 내부 위젯으로의 포커스 이동만으로는 취소하지 않습니다.
- 카드 처리 중 두 버튼을 잠그고, 처리 완료 또는 실패 후 정확한 요청만
  초기화할 수 있는 인터페이스를 제공합니다.
- 마우스 또는 키보드 Space로 선택 가능. Enter는 카드 HID 입력의 완료
  신호로 사용될 예정이므로 버튼 선택에 연결하지 않았습니다.
- 실제 DB/RFID 미연동 상태를 표시하며, 클릭만으로 성공 로그를 출력하지
  않습니다.

## 상태 모델

IDLE → CHECK_IN_SELECTED / CHECK_OUT_SELECTED → PROCESSING → IDLE.

선택 상태에서 같은 버튼 클릭/10초 만료/포커스 상실은 IDLE로 돌아갑니다.
선택이 다른 방향으로 바뀌면 새로 10초가 적용됩니다.

PROCESSING 상태에서는 선택과 취소를 모두 차단합니다. 소비한 선택은
즉시 사라지고 ProcessingRequest 객체 하나만 반환됩니다. 늦게 도착한
과거 처리 완료가 새로운 요청을 종료시키지 않도록 동일 객체의 identity로
완료를 확인합니다. 재실행 시 항상 IDLE입니다.

```python
# STEP 16.3.4에서 실제 완성된 카드 태그에 연결할 인터페이스 예시.
# 아직 이 흐름은 GUI 엔트리에 연결되어 있지 않습니다.
request = window.begin_processing()
if request is None:
    window.append_log("버튼을 눌러주세요.", level="warning")
else:
    try:
        result = service.process(scan, action=request.action)
        # commit 확인 후 결과에 따른 로그/비프음 표시
    finally:
        window.finish_processing(request)
```

실제 장애/커밋 여부 처리, 카드 버퍼와 재입력 차단은 후속 단계에서
구현합니다. window.begin_processing/finish_processing은 Tk 메인 스레드에서
호출해야 하며 파일/DB 접근을 자체 수행하지 않습니다.

## 클릭 비프음

기존 출퇴근 성공/실패 패턴은 그대로 유지하고, 버튼 선택 피드백만 별도
winsound.Beep(1400, 55) 패턴을 적용했습니다. 55ms의 짧은 음이며
백그라운드 daemon thread에서 재생되어 Tk 이벤트 루프를 차단하지 않습니다.
동시 재생 및 밀린 음이 뒤늦게 발생하지 않도록 재생 중의 매우 빠른
추가 클릭음은 생략합니다. 버튼 상태와 동작 자체는 정상 처리됩니다.

마우스 클릭에 의한 선택/전환/동일 버튼 취소에 소리를 요청합니다.
시간 초과, 포커스 상실, 처리 중 차단은 소리를 재생하지 않습니다.
오디오 장치나 winsound 재생 실패 시 한 번만 화면에 경고하고 더 이상
재시도하지 않습니다. 오디오 기능은 실제 Windows에서 확인이 필요합니다.
--no-sound로 클릭 음을 끌 수 있습니다.

## 기존 Windows 자동 스크롤 문제 보완

STEP 16.3.2에서 Windows Tk test_real_log_scrolls_to_newest의 yview 값이
1.0보다 약간 작게 보고되었던 문제를 고려했습니다.
로그 추가 직후 yview_moveto(1.0), 배치/크기 변경 후 coalesced after_idle
스크롤을 적용했습니다. 기존 숫자 비율 단정 대신 실제 마지막 로그
내용 및 dlineinfo의 화면 표시 여부를 검증합니다. Windows DPI 및 실제
화면 확인은 별도 필요합니다. DB나 근무 기록에는 영향이 없습니다.

## 파일 구조

attendance_gui.py — --no-sound 옵션 및 신규 UI 실행 (수정)
app/employee_gui/
  main_window.py — 선택 상태/타이머/포커스 및 음 재생 연결 (수정)
  rounded_button.py — Canvas 커스텀 버튼 (신규)
  button_state.py — 테스트 가능한 독립 상태 머신 (신규)
  click_feedback.py — 비동기 비프음 및 예외 처리 (신규)
  log_view.py — 자동 스크롤 개선 (수정)
tests/
  test_employee_gui.py — 기존 테스트 업데이트 및 상태 통합 검증
  test_employee_button_state.py — 상태 머신, 클릭음, Canvas 처리기 검증

## 테스트

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_employee*.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

이번 작업 환경에는 사용 가능한 GUI 디스플레이와 Windows winsound가
없습니다. 실제 Tk 표시/실제 비프음은 검증하지 못했고, 해당 테스트는
Windows 데스크톱에서 실행할 수 있도록 제공했습니다. 상태/시간/실행
엔트리/비프음 스레드/오류 등 GUI 없는 테스트는 실행했습니다.

Windows 확인:
1. 기본 창 및 최소 크기/최대화에서 두 버튼과 글자 표시
2. 출근, 같은 버튼 취소, 출근→퇴근 전환 및 각 클릭의 짧은 비프음
3. 선택 후 10초 대기 시 자동 초기화 (무음)
4. Alt+Tab 또는 최소화 시 초기화 (무음)
5. 여러 차례 클릭 후 최신 로그가 보이는지
6. --no-sound 실행 시 무음, 버튼 상태 정상 처리
7. 실제 출퇴근 기록 또는 성공 메시지를 생성하지 않는지

## Commit

```bash
git add attendance_gui.py app/employee_gui/ tests/test_employee_gui.py tests/test_employee_button_state.py STEP16_3_3_README.md STEP16_3_3_TEST_RESULTS.txt
git commit -m "feat: add employee attendance button states and click feedback"
```
