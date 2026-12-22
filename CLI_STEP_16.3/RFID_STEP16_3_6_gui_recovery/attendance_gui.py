"""STEP 16.3.6 employee HID GUI. Default existing CLI config, explicit preview."""
import argparse
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="RFID 직원용 GUI (STEP 16.3.6)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--config", help="Existing cli_config.json (default: project root)")
    group.add_argument("--preview", action="store_true", help="화면 테스트 · DB/RFID 미연동")
    group.add_argument("--diagnose-hid", action="store_true", help="GUI HID 진단 · DB 미연결")
    parser.add_argument("--no-sound", action="store_true", help="Disable all GUI sounds")
    parser.add_argument("--no-auto-backup", action="store_true", help="자동 백업 비활성화")
    parser.add_argument("--diagnose", action="store_true", help="DB/복구 저널 읽기 전용 진단")
    parser.add_argument("--ack-recovery", action="store_true", help="관리자가 DB/로그 확인 후 복구 승인")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--worker-config-sha256", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if (args.preview or args.diagnose_hid) and (args.diagnose or args.ack_recovery or args.worker):
        parser.error("Preview/HID diagnostics cannot be combined with recovery or worker options")
    if args.diagnose and (args.ack_recovery or args.worker):
        parser.error("Read-only diagnosis cannot acknowledge recovery or launch a worker")
    if args.worker_config_sha256 and not args.worker:
        parser.error("Internal worker option")

    if not (args.preview or args.diagnose_hid):
        from app.infrastructure.cli_deployment import load_config, default_config_path
        from app.employee_gui.supervisor import supervise, diagnose, STARTUP_FAILURE
        try:
            config = load_config(args.config or default_config_path())
            if args.diagnose:
                return diagnose(config)
            if not args.worker:
                return supervise(config, acknowledge=args.ack_recovery, no_sound=args.no_sound,
                                 no_auto_backup=args.no_auto_backup)
            if args.worker_config_sha256 != config.fingerprint:
                print("GUI_CONFIG_CHANGED: 설정 파일 확인 후 다시 실행하세요.", file=sys.stderr)
                return STARTUP_FAILURE
            args.loaded_config = config
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"STARTUP_ERROR ({type(exc).__name__}): 설정/DB/복구 저널을 확인하세요.", file=sys.stderr)
            return STARTUP_FAILURE

    try:
        import tkinter as tk
        from app.employee_gui.main_window import EmployeeAttendanceWindow
    except ImportError:
        print("Tkinter is unavailable. Check Python's Tcl/Tk installation.", file=sys.stderr)
        return 11 if args.worker else 1
    try:
        root = tk.Tk()
    except tk.TclError:
        print("Cannot open a graphical display. Run in a desktop session.", file=sys.stderr)
        return 11 if args.worker else 1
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
    from app.infrastructure.cli_deployment import load_config, default_config_path
    from app.infrastructure.attendance_recovery import RecoveryRequired
    from app.employee_gui.supervisor import CONTROLLED_FAILURE, STARTUP_FAILURE, RECOVERY_REQUIRED
    import signal
    from scripts.windows_autostart import AlreadyRunning
    from app.employee_gui.session import open_session
    from app.employee_gui.main_window import EmployeeAttendanceWindow
    from app.employee_gui.controller import AttendanceController
    from app.employee_gui.operations import GuiOperations, LoggingInitError
    try:
        config = getattr(args, "loaded_config", None) or load_config(args.config or default_config_path())
        sound_enabled = not (args.no_sound or config.no_sound)
        operations = GuiOperations(config, sound=sound_enabled,
                                   backup=not getattr(args, "no_auto_backup", False))
        with open_session(config, runtime_scope=operations.logging_scope,
                          supervised=getattr(args, "worker", False),
                          acknowledge=getattr(args, "ack_recovery", False)) as session:
            operations.start(session)
            if getattr(args, "ack_recovery", False):
                operations.warning("RECOVERY_ACK_ACCEPTED: read-only checks passed; no automatic replay")
            mode = "HID · 실제 출퇴근 기록" if config.mode == "HID" else "TEST · 검토 이벤트만 저장"
            window = EmployeeAttendanceWindow(root, sound=sound_enabled, feedback=operations.audio,
                preview=False, status_suffix=mode, operating_status="시스템 상태 확인 중",
                startup_message=f"지점/단말기: {config.branch} / {config.device} | {mode}")
            if operations.clock_hold:
                window.append_log("시스템 시각 보류 상태 · 관리자 확인이 필요합니다.", level="warning")
            controller = AttendanceController(window, session, operations=operations)
            # Tk otherwise reports callback exceptions and keeps accepting input.
            def callback_error(_type, exc, _traceback):
                controller._fail("GUI 내부 오류. 재태그 금지 · 관리자 확인 필요.", exc,
                                 phase="OUTPUT", committed=None)
            root.report_callback_exception = callback_error

            shutdown_requested = False
            def request_shutdown(_signum, _frame):
                nonlocal shutdown_requested
                shutdown_requested = True

            def poll_shutdown():
                if shutdown_requested and not controller.closed:
                    # Block new cards immediately and let the existing poll finish.
                    controller.request_shutdown()
                if not controller.closed:
                    root.after(250, poll_shutdown)

            previous = signal.signal(signal.SIGINT, request_shutdown)
            try:
                root.after(250, poll_shutdown)
                root.mainloop()
            except KeyboardInterrupt:
                shutdown_requested = True
            finally:
                signal.signal(signal.SIGINT, previous)
            if session.pending is not None or session.journal.read() == "IN_FLIGHT":
                operations.exit_code = RECOVERY_REQUIRED
            elif controller.failed:
                operations.exit_code = CONTROLLED_FAILURE
            else:
                operations.exit_code = 130 if shutdown_requested else 0
            return operations.exit_code
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: 기존 CLI 또는 직원용 GUI를 정상 종료해주세요.", file=sys.stderr)
        return 4
    except RecoveryRequired:
        print("RECOVERY_REQUIRED: 이전 태그의 DB/로그 확인 후 --ack-recovery로 실행하세요.", file=sys.stderr)
        return RECOVERY_REQUIRED
    except LoggingInitError:
        print("STARTUP_ERROR (LOG_INIT_ERROR): 시스템 로그 파일을 열 수 없습니다. 권한과 디스크 공간을 확인하세요.", file=sys.stderr)
        return STARTUP_FAILURE
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print(f"STARTUP_ERROR ({type(exc).__name__}): 설정/DB/지점·단말/복구 상태를 확인해주세요.", file=sys.stderr)
        return STARTUP_FAILURE


if __name__ == "__main__":
    raise SystemExit(main())
