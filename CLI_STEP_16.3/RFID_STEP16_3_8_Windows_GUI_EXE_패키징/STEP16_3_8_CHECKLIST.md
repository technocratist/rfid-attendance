# STEP 16.3.8 Windows EXE 검증표

운영 PC/Windows 버전: __________
빌드 Python/SQLite/PyInstaller 버전: __________
시험 날짜: __________

자동 회귀 테스트와 실제 Windows 테스트를 분리합니다. 운영 DB에는 장애를 유도하지 않습니다.

|번호|검증 항목|기대 결과|실제 결과|
|---:|---|---|---|
|1|Windows 빌드|gui_dist/attendance_gui.exe와 _internal 생성, GUI PE 및 self-test 통과| |
|2|EXE 미리보기|추가 CMD 창 없이 GUI 실행| |
|3|EXE 실제 카드 시험|STEP16.3.7 정상 8개 결과, DB·로그 검증 PASS| |
|4|외부 파일|기존 cli_config/DB/로그/백업 경로 유지, EXE 내부 운영 DB 없음| |
|5|별도 Python 없는 대상 PC|전체 gui_dist 배치 시 실행| |
|6|EXE 중복 실행|하나의 실제 출퇴근 창, 중복 안내| |
|7|CLI/GUI 동시 실행 차단|같은 DB에 출퇴근 처리 중복 없음| |
|8|시험 worker 유휴 상태 강제 종료|지정 지연 후 새 GUI, 선택 해제, DB 기록 없음| |
|9|GUI X 정상 종료|감독도 종료, 자동 재실행 없음| |
|10|바로가기 생성 및 더블클릭|GUI 직접 구동, CMD 없음| |
|11|기존 CLI 작업 전환|동일 예약 작업 1개, GUI action, 기존 CLI 미실행| |
|12|로그아웃/재로그인 또는 재부팅 후 로그인|자동 GUI 구동, DB 연결 및 HID 입력 정상| |
|13|시스템 로그·백업|설정된 외부 폴더에 로그·백업 정상| |

결과: PASS / FAIL / NOT RUN
실제 Windows에서 모든 요구 항목 검증 전에는 전체 실기기 검증 완료로 기록하지 않습니다.
