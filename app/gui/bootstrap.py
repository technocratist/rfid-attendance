"""Administrator entry-point orchestration; safe to import without a display."""
import argparse
import sys

from app.gui.context import AdminContext, AdminSettings
from app.gui.navigation import PAGE_KEYS, PAGES
from app.gui.page_navigator import PageTransitionError
from app.models.auth import AuthError, validate_idle_timeout_seconds
from app.infrastructure.cli_deployment import DeploymentError


def _idle_timeout(value):
    try:
        return validate_idle_timeout_seconds(int(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("1~86400초의 정수를 입력하세요.") from exc


def build_parser():
    parser = argparse.ArgumentParser(description="RFID 관리자 GUI | STEP 18.10.1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true",
                      help="구조 확인용 독립 화면 (DB 및 로그인 사용 안 함)")
    mode.add_argument("--preview-layout", action="store_true",
                      help="메인 레이아웃 미리보기 (실제 DB 및 로그인 사용 안 함)")
    mode.add_argument("--preview-styles", action="store_true",
                      help="공통 입력/버튼/테이블 스타일 미리보기 (DB 및 로그인 사용 안 함)")
    mode.add_argument("--preview-dialogs", action="store_true",
                      help="공통 확인/알림/입력 팝업 미리보기 (DB 및 로그인 사용 안 함)")
    mode.add_argument("--preview-dashboard", action="store_true",
                      help="가상 대시보드 미리보기 (DB 및 로그인 사용 안 함)")
    mode.add_argument("--preview-system", action="store_true",
                      help="시스템 상태 미리보기 (DB 및 로그인 사용 안 함)")
    mode.add_argument("--list-pages", action="store_true",
                      help="화면 경로 목록 출력 (Tk/DB 사용 안 함)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--db", help="기존 SQLite DB 경로 (기본: data/attendance.db)")
    group.add_argument("--config", help="직원용 GUI의 기존 cli_config.json 사용")
    parser.add_argument("--branch-code", help="지점 코드 (--db 사용 시 선택)")
    parser.add_argument("--page", choices=PAGE_KEYS,
                        help="로그인 성공 후 최초 화면 (기본: home)")
    parser.add_argument("--idle-timeout-seconds", type=_idle_timeout,
                        help="관리자 유휴 세션 만료 시간(초, 기본: 900)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if (args.preview or args.preview_layout or args.preview_styles or args.preview_dialogs or args.preview_dashboard or args.preview_system or args.list_pages) and any(
        value is not None for value in (args.db, args.config, args.branch_code, args.page, args.idle_timeout_seconds)
    ):
        parser.error("--preview/--preview-layout/--preview-styles/--preview-dialogs/--preview-dashboard/--preview-system/--list-pages cannot be combined with DB or page options")
    if args.config is not None and args.branch_code is not None:
        parser.error("--config already defines the branch; omit --branch-code")
    if args.list_pages:
        for spec in PAGES:
            print(f"{spec.key}\t{spec.title}")
        return 0

    try:
        import tkinter as tk
    except ImportError:
        print("Tkinter is unavailable. Check Python's Tcl/Tk installation.", file=sys.stderr)
        return 1

    context = None
    # Open the display first: a headless invocation must not authenticate or
    # touch the database. The preview never constructs an AdminContext.
    try:
        root = tk.Tk()
    except tk.TclError:
        print("Cannot open a graphical display. Run in a desktop session.", file=sys.stderr)
        return 1

    try:
        if args.preview:
            from app.gui.preview import StructurePreview
            StructurePreview(root)
        elif args.preview_layout:
            from app.gui.layout_preview import LayoutPreview
            LayoutPreview(root)
        elif args.preview_styles:
            from app.gui.style_preview import StylePreview
            StylePreview(root)
        elif args.preview_dialogs:
            from app.gui.dialog_preview import DialogPreview
            DialogPreview(root)
        elif args.preview_dashboard:
            from app.gui.layout_preview import LayoutPreview
            LayoutPreview(root, dashboard=True)
        elif args.preview_system:
            from app.gui.layout_preview import LayoutPreview
            LayoutPreview(root, system=True)
        else:
            options = dict(db=args.db, branch_code=args.branch_code, config=args.config)
            if args.idle_timeout_seconds is not None:
                options["idle_timeout_seconds"] = args.idle_timeout_seconds
            settings = AdminSettings.from_options(**options)
            context = AdminContext.create(settings)
            context.auth.enforce_role_schema()
            from app.gui.auth_controller import AuthController
            AuthController(root, context.auth, initial=args.page or "home", context=context)
        root.mainloop()
    except (AuthError, DeploymentError, OSError, ValueError, PageTransitionError) as exc:
        # Do not reveal deployment config contents or authentication secrets.
        if isinstance(exc, AuthError):
            message = str(exc)
        elif isinstance(exc, PageTransitionError):
            message = str(exc)
        else:
            message = "관리자 GUI 설정 오류: DB 경로, 설정 파일 및 지점 코드를 확인하세요."
        print(message, file=sys.stderr)
        return 1
    finally:
        try:
            if context is not None:
                context.auth.logout(reason="APP_CLOSED")
        finally:
            try:
                if root.winfo_exists():
                    root.destroy()
            except tk.TclError:
                pass
    return 0
