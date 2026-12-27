# STEP 17.5 — 공통 팝업 및 확인 다이얼로그

## 적용 방법 및 범위

STEP 17.4까지 적용된 프로젝트 루트에 ZIP 내용물을 그대로 병합합니다.
이번 ZIP은 전체 프로젝트가 아닌 신규·변경 파일만 담은 부분 업데이트입니다.
운영 DB, 설정 파일, 기존 EXE 및 가상환경은 포함하지 않습니다.

- 신규 pip 의존성 없음
- DB 및 마이그레이션 변경 없음
- CLI/직원용 GUI, RFID 출퇴근 Service/Repository, 기존 인증 Service 변경 없음
- STEP 17.4 공통 색상/폰트/버튼/Entry 스타일 재사용
- 기존 관리자 인증 프로토타입 및 10개 메뉴/화면 전환 구조 유지
- 실제 업무 저장·삭제·근태 수정 등은 후속 업무 단계에서 연결

## 실행 (프로젝트 루트, PowerShell)

    python admin_gui.py --preview-dialogs

공통 팝업의 동작을 독립적으로 확인하는 샘플입니다.
실제 DB 및 관리자 인증 Context를 생성하지 않습니다.
저장 버튼을 승인하면 샘플 저장 승인 횟수만 증가하고,
삭제 버튼을 승인하면 가상 샘플만 삭제 상태로 변경됩니다.
입력 팝업에서는 최대 40자 샘플 메모를 입력할 수 있습니다.
취소 시 상태는 변하지 않으며, 초기화로 모두 원상 복구됩니다.
운영 데이터는 읽거나 변경하지 않으며 인증 우회 옵션이 아닙니다.

기존 실행 옵션도 그대로 유지합니다.

    python admin_gui.py --preview
    python admin_gui.py --preview-layout
    python admin_gui.py --preview-styles
    python admin_gui.py --list-pages

--preview-dialogs는 위 모드 및 --db, --config, --branch-code, --page와 결합할 수 없습니다.

## 공통 API

| 함수 | 목적 | 반환값 |
|---|---|---|
| confirm_save(parent, theme, message, title=...) | 저장 승인 | True(승인), False(취소) |
| confirm_delete(parent, theme, message, title=...) | 삭제 승인 | True(승인), False(취소) |
| show_success(parent, theme, message, title=...) | 성공 안내 | None |
| show_error(parent, theme, message, title=...) | 오류 안내 | None |
| show_info(parent, theme, message, title=...) | 일반 안내 | None |
| show_warning(parent, theme, message, title=...) | 주의 안내 | None |
| ask_text(parent, theme, prompt, ...) | 한 줄 문자열 입력 | str(확인), None(취소) |

확인형에는 취소 버튼과 승인 버튼을 표시하며 **취소 버튼을 기본 포커스**로 지정합니다.
삭제 버튼에는 STEP 17.4의 danger 스타일(빨간색)을 적용합니다.
확인형에서 Esc, 창 닫기(X), 취소 버튼, 부모 창 폐쇄는 승인으로 처리하지 않습니다.
Enter는 포커스된 버튼에서만 해당 버튼을 실행하며,
입력 팝업의 Entry에서 Enter는 검증 후 제출합니다.
안내형의 확인 버튼 및 닫기는 값을 반환하지 않습니다.
긴 안내 메시지는 읽기 전용 스크롤 가능한 Text 영역에 표시합니다.

모든 공통 팝업은 Tk UI 스레드에서, 화면에 표시된 부모 위젯을 전달하여 사용합니다.
별도의 Tk 인스턴스나 mainloop를 생성하지 않으며 Toplevel/transient,
로컬 grab 및 wait_window로 모달 동작을 구현합니다.
닫을 때 이전 로컬 grab/포커스 복구를 시도하며 global grab은 교체하지 않습니다.
기존 모달 창 내부에서 사용하는 경우 그 모달을 부모로 전달합니다.
모달 대기 중 이벤트 루프가 동작하므로 DB 트랜잭션, 쓰기 잠금 등을
열어둔 상태에서 호출하지 않습니다. 승인 후에는 실제 Service에서 권한,
대상 데이터, 업무 상태를 재검증하고 DB 변경을 수행해야 합니다.

공통 입력 팝업은 한 줄 일반 문자열을 처리합니다.
비밀번호 전용 보안 입력 및 복수 필드 입력폼, 날짜/시각 선택은 별도 업무 단계 대상입니다.
문자열 기본 앞뒤 공백 제거, 필수 입력, 최대 길이 검증을 합니다.
required=False일 때 빈 입력의 정상 확인은 빈 문자열("")이고 취소는 None입니다.
strip=False로 공백 보존을 선택할 수 있습니다.
사용자 정의 validator는 정규화된 문자열을 받아 성공이면 None,
실패이면 사용자에게 표시할 오류 문자열을 반환합니다.
검증 콜백에서 예외 또는 잘못된 반환값 발생 시 안전한 메시지를 표시하고
입력 팝업을 유지합니다. validator는 동기식이며 데이터 변경을 수행하지 않아야 합니다.
입력값은 팝업 내부에서만 보관하며 로그/DB에 기록하지 않습니다.
팝업에 전달하는 메시지는 호출자가 사용자에게 보여줄 수 있는 텍스트로 구성해야 합니다
(내부 예외, 비밀값, 개인정보 원문을 그대로 전달하지 않습니다).

## 공통 API 사용 예제

    from app.gui.components.dialogs import (
        confirm_save, confirm_delete, show_success, show_error, ask_text,
    )

    # 실제 업무 화면에서 구현할 콜백의 예이며, 이번 단계가 DB를 수정하지는 않습니다.
    if confirm_save(self, self.theme, "직원 정보를 저장하시겠습니까?"):
        # 실제 저장은 향후 Service의 권한 확인 및 DB commit이 성공한 뒤
        # show_success(...)를 호출합니다. 저장 실패 시 show_error(...)를 사용합니다.
        pass

    if confirm_delete(self, self.theme, "선택한 항목을 삭제하시겠습니까?"):
        # Service에서 삭제 가능 여부와 권한 재검사 후 처리.
        pass

    reason = ask_text(self, self.theme, "수정 사유를 입력하세요.",
                      title="수정 사유", required=True, max_length=200)
    if reason is not None:
        # 확인한 문자열만 후속 업무 로직으로 전달. 취소와 빈 문자열 구분.
        pass

    code = ask_text(self, self.theme, "직원 코드를 입력하세요.",
                    max_length=12,
                    validator=lambda v: None if v.isdigit() else "숫자만 입력하세요.")

## 파일 구조

    app/gui/
      dialog_policy.py           # 종류별 스타일 및 순수 입력 검증 규칙
      components/dialogs.py      # ModalDialog / MessageDialog / TextInputDialog 및 API
      dialog_preview.py          # 독립 메모리 샘플
      bootstrap.py               # --preview-dialogs 실행 모드
    tests/test_admin_dialogs.py   # headless 및 실제 Tk 통합 테스트

## 테스트

    python -m unittest discover -s tests -p "test_admin_dialogs.py" -v
    python -m unittest discover -s tests -p "test_admin_*.py" -v
    python -m unittest discover -s tests -v

Windows 수동 검증:
1. --preview-dialogs를 실행하고 각 유형의 팝업을 열어봅니다.
2. 저장 확인에서 취소/확인을 각각 실행하여 승인 횟수가 확인 시에만 증가하는지 검사합니다.
3. 삭제 팝업에서 취소, X, Esc, 기본 포커스 상태의 Enter가 삭제를 승인하지 않는지 확인합니다.
4. 삭제 버튼 직접 클릭 시에만 샘플이 제거되고 초기화로 복원되는지 확인합니다.
5. 성공/오류/일반/주의 팝업의 제목·색상·확인 버튼 확인.
6. 입력 팝업에서 빈 문자열, 41자 이상, 정상 문자열, Esc, X, Enter를 확인합니다.
7. 팝업 실행 중 부모 창에 마우스로 입력할 수 없는지, 종료 후 정상 복구되는지 확인합니다.
8. 여러 번 반복해서 열고 닫아 모달 잠금이 남지 않는지 확인합니다.
9. 기존 --preview-layout 및 --preview-styles의 동작과 전체 테스트를 확인합니다.

## 검증 결과

- Linux / Python 3.12.16 / Tk 9.0 / SQLite 3.55.0
- 신규 테스트 41건: 29건 통과, 실제 Tk 창 테스트 12건 DISPLAY 부재로 Skip.
- Windows의 실제 모달 동작, 포커스, 키 입력 및 고 DPI/멀티 모니터 배치는 수동 검증 필요.
  창 위치는 Tk의 화면 크기를 이용하여 부모 중앙 및 기본 화면 경계에 배치하는 방식이며,
  네이티브 Windows 모니터별 작업 영역 API를 사용하지 않습니다.
- 전체 테스트 604건: 539건 통과 / 63건 Skip / 실패 1건 / 오류 1건.
- 남은 실패/오류는 STEP 17.4와 동일한 Rich 미설치 환경의
  test_rich_cli_output, test_self_test_works_without_config_or_external_db입니다.
  기존 CLI 코드 및 테스트를 변경하지 않았습니다.

상세 로그: STEP17_5_TEST_RESULTS.txt, STEP17_5_FULL_TEST_RESULTS.txt

Git commit:

    feat(admin-gui): add reusable modal confirmation and input dialogs
