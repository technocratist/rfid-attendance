# STEP 16.3.2 — 직원용 Tkinter 기본 GUI

## 범위

STEP 16.3.1까지 적용된 프로젝트에 추가하는 증분 패치입니다.
기존 CLI/관리자 GUI, Service, Repository, SQLite 스키마에 변경이 없습니다.

이번에는 기본 화면과 표시 기능만 구현합니다. **운영 출퇴근 기록을
생성하지 않습니다.** RFID 입력, 버튼 선택 상태/타임아웃, Service/DB
연결, 비프음·시스템 로그, 잠금·장애 복구와 EXE 패키징은 다음 단계입니다.

## 새 파일

- attendance_gui.py: 직원용 GUI 실행 진입점
- app/employee_gui/__init__.py: 직원용 GUI 독립 패키지
- app/employee_gui/main_window.py: 메인 창 / 버튼 / 상태 / 레이아웃
- app/employee_gui/log_buffer.py: KST 타임스탬프 및 bounded 인메모리 로그
- app/employee_gui/log_view.py: 읽기 전용 컬러 로그, 스크롤바
- tests/test_employee_gui.py: 화면 없는 테스트 및 실제 Tk 위젯 테스트
- STEP16_3_2_TEST_RESULTS.txt: 실제 테스트 결과

관리자 GUI의 app/gui 패키지와 분리했습니다.

## 적용 및 실행 (Windows)

ZIP을 기존 프로젝트 루트에 풀어 신규 파일을 추가합니다.
기존 DB를 초기화하거나 변경하지 마십시오.
Python에 Tcl/Tk 지원이 설치되어 있어야 합니다. 새 외부 패키지는
필요하지 않습니다.

```powershell
.\.venv\Scripts\python.exe -m tkinter
.\.venv\Scripts\python.exe attendance_gui.py
```

첫 번째 명령은 Python Tcl/Tk 설치를 점검하는 선택 사항입니다.
이미 가상환경을 활성화했다면 python attendance_gui.py만 실행하면 됩니다.

## 화면

- 창 제목: RFID 출퇴근 관리
- 초기 크기: 900×600, 최소 크기: 640×420 (Tk geometry 단위)
- 출근/퇴근 버튼: 좌우 동일 폭, 초록/파랑, 큰 글자. grid weight와
  uniform 그룹으로 창 크기에 대응합니다. 버튼 글자 크기는 22~44pt
  범위로 조절합니다.
- 하단 처리 로그: 날짜/시각(KST), 메시지, 수준별 색상, 읽기 전용 Text와
  세로 스크롤바. 새 로그가 오면 최신 줄로 이동합니다.
- 화면 로그는 기본 최근 200개 항목만 메모리에 유지합니다.
  프로그램 종료 시 화면 로그는 사라집니다. 기존 파일 로그는 이번
  화면 테스트를 위해 변경하거나 생성하지 않습니다.
- 하단 상태: 화면 테스트 · DB / RFID 미연동.

출근/퇴근 클릭 시 각각 "출근 버튼 클릭 · 화면 테스트 (저장 없음)",
"퇴근 버튼 클릭 · 화면 테스트 (저장 없음)" 메시지만 출력합니다.
실제 출근·퇴근 완료라고 표시하지 않습니다. 화면 설계 단계이므로 카드
태그 처리와 버튼의 선택 상태 유지 및 해제는 아직 동작하지 않습니다.

## 다음 단계 연결용 인터페이스

```python
# 이후 단계에서 Controller가 연결할 UI 인터페이스.
window = EmployeeAttendanceWindow(root, on_action=handle_action)
# handle_action은 CHECK_IN 또는 CHECK_OUT UI 입력을 전달받음.

# 실제 Service commit 확인 후에만 다음 단계에서 호출할 예시:
window.append_log("김민수 | 출근 완료", level="check_in", timestamp=result.tagged_at)
window.set_status("카드 태그 대기")
```

append_log 수준: info, check_in, check_out, warning, error.
timestamp는 UTC epoch 정수 초이며 생략하면 현재 시간을 사용합니다.
제어문자와 개행은 ?로 치환해 로그 한 항목이 여러 줄로 위장되지 않도록
합니다. Tk 위젯에 접근하는 함수는 모두 Tk 메인 스레드에서 호출하십시오.

## 테스트

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_employee_gui.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

신규 테스트는 총 28개입니다. 화면 없는 테스트 21개는 로그 형식·제한,
실행 진입점, 모의 위젯 레이아웃, 정확한 버튼 요청, 화면 전용 메시지 등을
확인합니다. 실제 Tk 위젯 테스트 7개는 사용 가능한 디스플레이가 있을 때
실행되며, 창 제목/버튼/로그 색상·내용/스크롤/실제 크기 변경을 점검합니다.
이번 개발 환경에서는 그래픽 디스플레이를 열 수 없으므로 실제 Tk 위젯
테스트 7개를 건너뛰었습니다. 화면 시각 검수 및 Windows 최소 크기와 DPI
별 배치는 사용자 Windows 환경에서 검증해야 합니다. 실제 RFID 장치나
Windows EXE 검증은 포함하지 않았습니다.

### Windows 수동 화면 테스트 체크리스트

- 창에서 출근/퇴근 버튼이 같은 폭으로 표시되는지
- 양쪽 버튼 클릭 시 화면 테스트 메시지만 출력되는지
- 로그 날짜/시각 및 읽기 전용 스크롤 상태가 정상인지
- 최소 크기, 기본 크기, 최대화 및 복원에서 버튼/로그가 잘리지 않는지
- Windows 디스플레이 배율(100%, 125%, 150%)에서 한글이 잘 보이는지
- 종료 시 오류가 없으며 운영 DB가 변경되지 않는지

## Commit

```bash
git add attendance_gui.py app/employee_gui/ tests/test_employee_gui.py STEP16_3_2_README.md STEP16_3_2_TEST_RESULTS.txt
git commit -m "feat: add employee attendance Tkinter GUI shell"
```
