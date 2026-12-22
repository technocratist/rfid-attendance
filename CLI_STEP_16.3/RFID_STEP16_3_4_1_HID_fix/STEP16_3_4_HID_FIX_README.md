# STEP 16.3.4 HID 입력 보완판
## 적용
기존 STEP16.3.4가 적용된 프로젝트 루트에 압축을 풀고 덮어쓰기.
CLI/GUI 프로그램은 적용 전 종료. 기존 DB/config 또는 Service/Repository는 수정하지 않음.
추가 패키지 없음.

## 진단된 증상 및 변경
현장 확인: Notepad UID+Enter 정상, GUI 버튼 누르고 태그해도 선택이 소비되지 않고 10초 후 취소.
따라서 GUI가 완성된 카드 프레임을 전달하지 못하는 입력 구간 의심. 실제 Windows 키 이벤트는 아직
직접 재현하지 못했으므로 근본 원인이 확정된 것은 아님.
기존 root 포커스 대신 실제 매핑된 Tk Entry(읽기 전용 상태 표시)를 사용, 직접 KeyPress 바인딩을
연결하고 버튼 클릭 후 idle 시점에 포커스를 확인. 창 밖의 키 입력을 전역 수집하거나
다른 앱에서 포커스를 강제로 빼앗지 않음. 입력 필드 외의 기존 위젯용 바인딩 유지.
ASCII 숫자 키 및 숫자 키패드 keysym에서 char가 비었을 때만 제한적으로 보완.
Enter 및 문자 수신 상태 표시. 원시 UID는 화면/진단 터미널에 출력하지 않음.

## 1. DB 없는 진단
```powershell
python attendance_gui.py --diagnose-hid
```
GUI에 상태가 RFID 진단 · DB 미연결로 표시.
창의 RFID 입력 상태 필드(또는 출근/퇴근 버튼)를 클릭하고 실제 카드를 태그.
정상 수신 예: "UID 10자리 + Enter 수신 정상 (DB 미저장)".
버튼 선택 여부와 무관하게 수신 테스트가 가능하며, 설정 파일이나 DB를 열지 않음.
터미널에 KEY PRINTABLE / KEY ENTER, state, char_len 및 FOCUS 메시지 출력.
UID 숫자 자체는 출력하지 않음. 여전히 무반응이라면 터미널의 FOCUS/KEY 메시지와
화면의 RFID 입력 상태를 확인. KEY ENTER만 나타나는지, Ctrl/Alt 키 상태가 나타나는지,
아무 KEY 메시지도 없는지 전달하면 추가 분석 가능.

## 2. 기존 GUI 실제 연동
진단을 종료한 뒤 먼저 별도 테스트 DB로 실행:
```powershell
python attendance_gui.py --config .\cli_config.json
```
기존 CLI/EXE 및 자동 실행은 중지. 모드가 HID이면 실제 기록이 저장되므로 DB 경로 확인.
버튼 미선택 카드 → "버튼을 눌러주세요.", DB 저장 없음.
출근/퇴근 버튼 선택 + 태그 → 해당 명시적 처리 결과, 버튼 초기화.
퇴근 완료 후 버튼 없이 재태그 → 추가 근무 기록 없음.
DB 성공 여부가 확정되지 않는 오류가 발생하는 경우 기존 차단 및 복구 정책 적용.

## 테스트
```powershell
python -m unittest discover -s tests -p "test_employee*.py" -v
python -m unittest discover -s tests -v
```
Windows 실제 장비/화면 테스트 필요. Linux 그래픽 환경 부재로 일부 실제 Tk 테스트 skip.
