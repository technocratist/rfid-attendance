# STEP 17.4 — 공통 버튼·입력창·테이블 스타일

## 적용 및 범위

STEP 17.3 (STEP 17.1 Windows 수정본 및 STEP 17.2 포함)까지 적용된
프로젝트 루트에 ZIP 파일의 내용물을 병합합니다.
기존 프로젝트를 삭제하거나 운영 DB/설정/EXE를 덮어쓰지 않습니다.
이번 ZIP은 변경 및 추가 파일만 포함하는 부분 업데이트입니다.

- Python/Tkinter 외 신규 의존성 없음
- 운영 DB, 마이그레이션, 출퇴근 Service/Repository, 직원용 GUI/CLI 변경 없음
- 관리자 인증 방식/권한, 메뉴 10개 및 Route Key, 화면 생명주기 유지
- 기존 관리자 로그인 창과 헤더, 안내 페이지는 공통 위젯 생성 helper 사용
- 기존 STEP 17.1~17.3의 실행 옵션 유지
- 업무 기능과 STEP 17.5 공통 확인 다이얼로그는 아직 연결하지 않음

## 실행 (프로젝트 루트, PowerShell)

    python admin_gui.py --preview-styles

실행 화면은 업무 프로그램이 아니라 독립적인 공통 컴포넌트 미리보기입니다.
24개의 가상 직원 행만 생성하며, 실제 DB 또는 로그인 Service를 호출하지 않습니다.
검색어/근무지/재직 여부 검색, 행 선택, 선택 샘플 제거 및 초기화를 시험합니다.
검색어를 20자 초과 입력하고 검색하면 오류 상태의 입력창과 안내문을 확인할 수 있습니다.
행 미선택 상태에서 제거 버튼은 비활성화됩니다.
선택 샘플 제거는 미리보기의 메모리에만 적용되며 초기화로 복원됩니다.
관리자 인증 우회 옵션이 아니며 --db, --config, --branch-code, --page와 함께 사용 불가.

    python admin_gui.py --preview-layout
    python admin_gui.py --list-pages

기존 레이아웃 및 메뉴 회귀 확인용입니다.

## 디자인 시스템

| 용도 | 색상 |
|---|---|
| 메인 배경 | #F3F6FA |
| 패널/기본 입력 | #FFFFFF |
| 일반 텍스트 | #18283D |
| 보조 텍스트 | #52647A |
| 경계선 | #DCE3ED |
| 기본/선택 버튼 | #235CC8 |
| 기본 버튼 hover/pressed | #19499F |
| 오류/위험 버튼 | #B4232B |
| 오류 입력 배경 | #FFF1F2 |
| 비활성 배경 | #E8EDF3 |
| 읽기 전용 배경 | #F1F4F8 |
| 테이블 헤더 | #E8EEF6 |
| 테이블 교차행 | #F5F8FC |

공통 여백: XS 4 / SM 8 / MD 12 / LG 16 / XL 24 (Tk 좌표에 사용하는 px).
글꼴 우선순위: Malgun Gothic, 맑은 고딕, Noto Sans CJK KR, Apple SD Gothic Neo,
없으면 TkDefaultFont의 실제 family. 기존 폰트 이름 및 크기를 유지하며
입력, 테이블, 테이블 헤더 역할을 각각 10pt로 추가합니다.
테이블 행 높이: max(30, 테이블 글꼴 linespace + 12) px.
Tk의 포인트 단위 글꼴 설정과 실제 글꼴 높이를 활용합니다.
기존 clam 테마 선택을 유지합니다. 모든 스타일 등록 이름은 Admin. 접두어를
사용하며 기본 TButton/TEntry/Treeview의 설정은 직접 덮어쓰지 않습니다.
다만 clam 테마 적용 자체는 관리자 프로세스의 ttk 테마 선택이며,
운영체제별 네이티브 드롭다운/체크박스 세부 렌더링 차이는 있을 수 있습니다.
고 DPI 환경의 여백/클리핑은 실제 Windows에서 확인해야 합니다.

## 공통 스타일 명세

| 컴포넌트 | 스타일 이름 | 적용 내용 |
|---|---|---|
| 기본 버튼 | Admin.Primary.TButton | 파란색, 활성/클릭/비활성 |
| 보조 버튼 | Admin.Secondary.TButton | 흰색, 경계선, 활성/클릭/비활성 |
| 위험 버튼 | Admin.Danger.TButton | 빨간색, 활성/클릭/비활성 |
| 사이드바 버튼 | Admin.Nav.TButton / Admin.Selected.TButton | 기존 스타일 유지 |
| 홈 바로가기 | Admin.Tile.TButton | 기존 스타일 유지 |
| Entry | Admin.Entry.TEntry | 기본/포커스/비활성/읽기 전용/오류 |
| Password Entry | Admin.Password.TEntry | 기존 스타일 이름, 마스킹 |
| Combobox | Admin.TCombobox | 기본 읽기 전용, 활성/비활성/오류 |
| Checkbutton | Admin.TCheckbutton / Admin.Page.TCheckbutton | 패널/페이지 배경, 선택/비활성 |
| Treeview | Admin.Treeview | 행 높이, 선택 강조, 표 데이터 |
| 테이블 헤더 | Admin.Treeview.Heading | 헤더 폰트 및 배경 |
| 스크롤바 | Admin.Vertical.TScrollbar / Admin.Horizontal.TScrollbar | 수직/수평 스크롤 |

ttk 상태 맵의 우선순위에서 비활성 상태가 클릭/hover/오류/포커스에 앞섭니다.
읽기 전용과 오류 등 기존 위젯 상태 플래그는 set_invalid() 호출로 소실되지 않습니다.
버튼의 위험 색상은 시각 스타일일 뿐 삭제 정책/권한/확인 다이얼로그가 아닙니다.

## 개발자 사용 예시

먼저 관리자 창의 Theme(root) 인스턴스를 생성하고 해당 창이 사용하는 동안 유지합니다.
위젯 생성 helper는 레이아웃을 강제하지 않으며 반환된 위젯을 pack/grid로 배치합니다.

    from app.gui.components import button, entry, combobox, checkbutton, set_invalid
    from app.gui.components.table import DataTable, TableColumn

    save = button(parent, "저장", on_save)
    cancel = button(parent, "취소", on_cancel, variant="secondary")
    delete = button(parent, "삭제", on_delete, variant="danger")
    name = entry(parent, theme)
    password = entry(parent, theme, password=True)
    branch = combobox(parent, theme, values=("본점", "2호점"))
    active = checkbutton(parent, "재직", variable=active_var)
    set_invalid(name, True)
    set_invalid(name, False)

    table = DataTable(parent, [
        TableColumn("code", "직원 코드", 140, 100, "center"),
        TableColumn("name", "이름", 200, 100),
    ])
    table.pack(fill="both", expand=True)
    table.set_rows([("id-1", ("00001", "예시 직원"))])
    selected = table.selected_ids()

테이블은 열 정의 및 행 ID/셀 개수를 검증한 뒤 표를 교체합니다.
숫자처럼 보이는 카드 UID 및 직원 코드는 호출자가 문자열로 전달해야 선행 0을
보존할 수 있습니다(이미 정수로 변환된 값은 복원하지 않습니다).
행 제거/교체 시 데이터 일관성은 호출자의 Service/Repository 책임입니다.
교차행 색상, 선택 강조, 수직/수평 스크롤, 재조회 시 기존 ID 선택 유지 기능을 제공합니다.
기본 단일 선택(browse)이며 selectmode 인수로 변경할 수 있습니다.
데이터 조회, 검색 SQL, 열별 정렬 정책, 수정/삭제 DB 동작은 다음 업무 단계에서 구현합니다.
Treeview는 table.tree로 접근 가능하며 행/헤더 이벤트를 후속 단계에서 연결할 수 있습니다.

## 구조

    app/gui/
      styles.py               # 공통 색상·폰트·여백 상수
      style_catalog.py        # 관리자 ttk 스타일/상태 맵 등록
      theme.py                # 폰트 선택 및 스타일 등록
      style_preview.py        # DB-free 인터랙티브 샘플
      bootstrap.py            # --preview-styles 모드
      components/
        widgets.py            # label, panel, button, entry, combobox, checkbutton, set_invalid
        table.py              # TableColumn, DataTable, 행 정규화
        header.py             # 기존 버튼 helper 연결
      auth_views.py           # 기존 인증 위젯의 공통 스타일 연결
      pages/placeholder.py    # 공통 홈 이동 버튼
    tests/test_admin_styles.py

## 테스트

    python -m unittest discover -s tests -p "test_admin_styles.py" -v
    python -m unittest discover -s tests -p "test_admin_*.py" -v
    python -m unittest discover -s tests -v

Windows 수동 검증:
1. --preview-styles 실행. 실제 DB나 관리자 계정 없이 실행되어야 합니다.
2. 직원명/코드 검색, 근무지 콤보박스, 재직 체크박스와 결과 건수 확인.
3. 버튼 hover/pressed/비활성 및 Tab 키 포커스 이동 확인.
4. 검색어 21자 이상 입력 후 검색하여 오류 표시 확인; 정상 검색으로 해제.
5. 표 행 선택 강조, 교차행, 헤더, 수직/수평 스크롤 확인.
6. 선택 샘플 제거, 초기화로 24건 복원 확인.
7. 창 크기 및 Windows 디스플레이 배율을 변경해 글자/행 높이 배치 확인.
8. --preview-layout에서 기존 10개 메뉴 이동 및 기존 인증 화면 확인.
9. 전체 테스트 실행.

## 검증 결과

- Linux / Python 3.12.16 / Tk 9.0 / SQLite 3.55.0
- 신규 테스트 25건: 20건 통과, 실제 Tk 창 테스트 5건 DISPLAY 없음으로 Skip.
- 실제 Windows 화면, 테마별 체크박스/콤보박스 렌더링, 고 DPI는 사용자 확인 필요.
- 전체 테스트 563건: 510건 통과 / 51건 Skip / 실패 1건 / 오류 1건.
- 남은 실패/오류는 STEP 17.3과 같은 Rich 패키지 미설치 환경의
  test_rich_cli_output, test_self_test_works_without_config_or_external_db입니다.
  기존 CLI 코드 및 테스트를 변경하지 않았습니다.

상세 로그: STEP17_4_TEST_RESULTS.txt, STEP17_4_FULL_TEST_RESULTS.txt

Git commit:

    feat(admin-gui): define shared widget styles and reusable data table
