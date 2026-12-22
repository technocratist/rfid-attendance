"""STEP 16.3.4 employee HID GUI. Default existing CLI config, explicit preview."""
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="RFID 직원용 GUI (STEP 16.3.4)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--config", help="Existing cli_config.json (default: project root)")
    group.add_argument("--preview", action="store_true", help="화면 테스트 · DB/RFID 미연동")
    parser.add_argument("--no-sound", action="store_true", help="Disable UI click sound")
    args = parser.parse_args(argv)

    try:
        import tkinter as tk
        from app.employee_gui.main_window import EmployeeAttendanceWindow
    except ImportError:
        print("Tkinter is unavailable. Check Python's Tcl/Tk installation.", file=sys.stderr)
        return 1
    try:
        root = tk.Tk()
    except tk.TclError:
        print("Cannot open a graphical display. Run in a desktop session.", file=sys.stderr)
        return 1
    try:
        if args.preview:
            EmployeeAttendanceWindow(root, sound=not args.no_sound)
            root.mainloop()
            return 0
        return run_live(root, args)
    finally:
        try:
            if root.winfo_exists():
                root.destroy()
        except tk.TclError:
            pass


def run_live(root, args):
    import sqlite3
    from app.infrastructure.cli_deployment import load_config, default_config_path, DeploymentError
    from scripts.windows_autostart import AlreadyRunning
    from app.employee_gui.session import open_session
    from app.employee_gui.main_window import EmployeeAttendanceWindow
    from app.employee_gui.controller import AttendanceController
    try:
        config = load_config(args.config or default_config_path())
        with open_session(config) as session:
            mode = "HID · 실제 출퇴근 기록" if config.mode == "HID" else "TEST · 검토 이벤트만 저장"
            suffix = f"DB 연결 정상 | {mode}"
            window = EmployeeAttendanceWindow(root, sound=not (args.no_sound or config.no_sound),
                preview=False, status_suffix=suffix,
                startup_message=f"지점/단말기: {config.branch} / {config.device} | {mode}")
            AttendanceController(window, session)
            root.mainloop()
            return 0
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: 기존 CLI 또는 직원용 GUI를 정상 종료해주세요.", file=sys.stderr)
        return 4
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        message = "RECOVERY_REQUIRED: 이전 태그 처리 상태를 확인해주세요." if isinstance(exc, DeploymentError) and "RECOVERY_REQUIRED" in str(exc) else "설정/DB/지점·단말/복구 상태를 확인해주세요. cli_config.json이 필요합니다."
        print(f"STARTUP_ERROR ({type(exc).__name__}): {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
