"""STEP 16.3.4 employee HID GUI. Default existing CLI config, explicit preview."""
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="RFID 직원용 GUI (STEP 16.3.4)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--config", help="Existing cli_config.json (default: project root)")
    group.add_argument("--preview", action="store_true", help="화면 테스트 · DB/RFID 미연동")
    group.add_argument("--diagnose-hid", action="store_true", help="GUI HID 진단 · DB 미연결")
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
        if args.diagnose_hid:
            return run_hid_diagnostic(root, args)
        return run_live(root, args)
    finally:
        try:
            if root.winfo_exists():
                root.destroy()
        except tk.TclError:
            pass


def run_hid_diagnostic(root, args):
    """Run the actual input/UI adapter without opening a DB or loading config."""
    from app.employee_gui.main_window import EmployeeAttendanceWindow
    from app.employee_gui.rfid_input import HIDInput
    window = EmployeeAttendanceWindow(root, sound=not args.no_sound, preview=False,
        status_suffix="RFID 진단 · DB 미연결",
        startup_message="RFID 입력 진단: UID는 표시하지 않으며 DB에 저장하지 않습니다.")

    def report(frame):
        if frame.error:
            window.append_log(f"입력 오류: {frame.error}", level="warning")
        else:
            window.append_log(f"UID {len(frame.raw_uid)}자리 + Enter 수신 정상 (DB 미저장)")
        window.cancel_selection()

    adapter = HIDInput(root, intent=lambda: window.intent_token, on_frame=report,
                       focus_widget=window.rfid_focus, on_status=window.set_rfid_status,
                       debug=lambda message: print(message, flush=True))
    window.set_selection_listener(lambda _action: adapter.focus())

    def close():
        adapter.close()
        window.close()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after_idle(adapter.focus)
    root.mainloop()
    return 0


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
