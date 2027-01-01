"""STEP 16.3.8 windowed EXE boundary. Keep the STEP16.3.6 application intact."""
import argparse
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import sys

import attendance_gui
from app.database.connection import get_connection
from app.employee_gui.supervisor import DUPLICATE, STARTUP_FAILURE, RECOVERY_REQUIRED, CONTROLLED_FAILURE
from app.infrastructure.cli_deployment import CrashJournal, default_config_path, load_config
from app.services.backup_service import SCHEMA_FILE
from scripts.recovery_status import inspect
from scripts.windows_autostart import AlreadyRunning, check_config, instance_lock

VERSION = "16.3.8"


def self_test(*, tk_factory=None):
    """No external DB/config, no attendance, no sound. Exercise bundled Tk on Windows."""
    import tkinter as tk
    from tkinter import font
    from app.employee_gui.main_window import EmployeeAttendanceWindow
    from app.employee_gui.session import open_session
    from app.employee_gui.controller import AttendanceController
    from app.employee_gui.operations import GuiOperations
    from app.infrastructure.attendance_alert_worker import AttendanceAlertWorker  # frozen import smoke only
    if os.name == "nt":
        import winsound
    if sqlite3.sqlite_version_info < (3, 38, 0):
        raise RuntimeError("SQLite 3.38+ required")
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        if conn.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise RuntimeError("Bundled schema invalid")
    if tk_factory is None and os.name != "nt":
        # Source-only headless smoke. Windows EXE must create a real Tk window.
        tk.Tcl().eval("info patchlevel")
    else:
        root = (tk_factory or tk.Tk)()
        try:
            root.withdraw()
            window = EmployeeAttendanceWindow(root, sound=False, preview=True)
            root.update_idletasks()
            window.close()
        finally:
            try:
                if root.winfo_exists():
                    root.destroy()
            except tk.TclError:
                pass
    print(f"GUI_SELF_TEST_OK SQLite={sqlite3.sqlite_version} schema=1")
    return 0


def check(config):
    """Noninteractive preflight for installer. No attendance, journal or log writes.

    Advisory locks may create empty lock files, as the live launcher does.
    Refuse while a CLI/GUI owns the DB, or an ambiguous tag needs review.
    """
    try:
        if not SCHEMA_FILE.is_file():
            raise RuntimeError("Bundled schema resource missing")
        with instance_lock(config.runtime_lock), instance_lock(config.db_lock):
            check_config(config.db, config.branch, config.device)
            state = CrashJournal(config.journal).read()
            with closing(get_connection(config.db, read_only=True)) as conn:
                code, report = inspect(conn, config.branch, config.device)
            if state == "IN_FLIGHT" or code != 0 or not report["integrity_ok"]:
                print("RECOVERY_REQUIRED: Check DB, clock, device and journal.", file=sys.stderr)
                return RECOVERY_REQUIRED
        print(f"GUI_STARTUP_CHECK_OK mode={config.mode} (no attendance recorded)")
        return 0
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: Close CLI/GUI before deployment.", file=sys.stderr)
        return DUPLICATE
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print(f"GUI_STARTUP_CHECK_FAILED ({type(exc).__name__})", file=sys.stderr)
        return STARTUP_FAILURE


class BoundedOutput(io.StringIO):
    """Windowed PyInstaller sets stdout/stderr to None. Keep bounded diagnostics."""
    def __init__(self, limit=65536):
        super().__init__()
        self.limit = limit
        self.truncated = False

    def write(self, s):
        room = self.limit - self.tell()
        if len(s) > room:
            self.truncated = True
        if room > 0:
            super().write(s[:room])
        return len(s)


def show_notice(message, *, error=False):
    # Native message box works even if the Tk runtime itself failed to load.
    if os.name == "nt":
        import ctypes
        flags = 0x10 if error else 0x40  # MB_ICONERROR / MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, str(message), "RFID 출퇴근 관리", flags | 0x10000)
    else:
        print(message, file=sys.stderr if error else sys.stdout)


def diagnosis_summary(output, errors, code):
    try:
        r = json.loads(output)
        return ("읽기 전용 DB 진단\n"
                f"무결성: {r.get('integrity_ok')}\n"
                f"외래 키 위반: {r.get('foreign_key_violations')}\n"
                f"단말 활성: {r.get('device_active')}\n"
                f"시각 보류: {r.get('clock_hold')}\n"
                f"미종료 근무: {r.get('branch_unclosed_sessions')}\n"
                f"복구 저널: {r.get('packaged_recovery_state')}\n"
                f"종료 코드: {code}\n\n"
                "근무 기록 및 시스템 로그는 관리자 확인이 필요합니다. 자동 복구 승인은 하지 않습니다.")
    except (TypeError, ValueError, AttributeError):
        return f"읽기 전용 DB 진단 실패 (코드 {code})\n{errors[:1000]}"


FAILURE_MESSAGES = {
    DUPLICATE: "기존 CLI 또는 직원용 GUI가 실행 중입니다. 기존 프로그램을 정상 종료해주세요.",
    CONTROLLED_FAILURE: "프로그램이 안전하게 중지되었거나 자동 재실행 한도에 도달했습니다. 시스템 로그를 확인해주세요.",
    STARTUP_FAILURE: "프로그램을 시작할 수 없습니다. 외부 cli_config.json, DB, 시스템 로그 및 실행 권한을 확인해주세요.",
    RECOVERY_REQUIRED: "이전 태그의 처리 결과가 불명확하거나 DB/시각 검토가 필요합니다. 재태그하지 말고 관리자에게 문의해주세요.",
}


def _dispatch(argv):
    # Keep all existing source options and behavior intact. The two special
    # modes are intentionally noninteractive for Start-Process -Wait.
    if "--self-test" in argv or "--check" in argv or "--version" in argv:
        parser = argparse.ArgumentParser(description="RFID GUI EXE packaging")
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--self-test", action="store_true")
        group.add_argument("--check", action="store_true")
        group.add_argument("--version", action="store_true")
        parser.add_argument("--config", type=Path)
        args = parser.parse_args(argv)
        if args.version:
            print(f"RFID GUI STEP {VERSION}")
            return 0
        if args.self_test:
            return self_test()
        try:
            return check(load_config(args.config or default_config_path()))
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"GUI_CONFIG_ERROR ({type(exc).__name__})", file=sys.stderr)
            return STARTUP_FAILURE
    return attendance_gui.main(argv)


def main(argv=None, *, windowed=None, notice=show_notice):
    argv = list(sys.argv[1:] if argv is None else argv)
    if windowed is None:
        windowed = bool(getattr(sys, "frozen", False))
    quiet = any(arg in argv for arg in ("--self-test", "--check", "--version", "--worker"))
    if not windowed:
        return _dispatch(argv)
    out, err = BoundedOutput(), BoundedOutput()
    # Provide real text streams rather than None to print/argparse/logging.
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = _dispatch(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        except Exception as exc:
            print(f"GUI_ENTRY_ERROR ({type(exc).__name__})", file=sys.stderr)
            # Unexpected worker crash: existing supervisor decides whether
            # a restart is safe based on exit code and durable IN_FLIGHT.
            code = 1 if "--worker" in argv else STARTUP_FAILURE
    if not quiet:
        if "--diagnose" in argv:
            notice(diagnosis_summary(out.getvalue(),err.getvalue(),code),error=code!=0)
        elif "--help" in argv or "-h" in argv:
            notice(out.getvalue()[:3200] or "RFID GUI",error=code!=0)
        elif code not in (0, 130):
            message = FAILURE_MESSAGES.get(code, "프로그램 실행에 실패했습니다. 시스템 로그를 확인해주세요.")
            detail = err.getvalue().strip()[:800]
            notice(f"{message}\n\n종료 코드: {code}" + (f"\n{detail}" if detail else ""),error=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
