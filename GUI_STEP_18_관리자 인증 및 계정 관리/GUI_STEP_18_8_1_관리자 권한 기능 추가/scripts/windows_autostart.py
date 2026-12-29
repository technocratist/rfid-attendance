"""Interactive attendance launcher, shared by Task Scheduler and manual starts.

Runs the existing attendance CLI in this process (no parallel child or retry).
The check mode only validates the existing database, without business writes.
"""
import argparse
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import sys

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.repositories.settings_repository import SettingsRepository

ROOT = Path(__file__).resolve().parents[1]


class StartupError(RuntimeError):
    pass


class AlreadyRunning(StartupError):
    pass


@contextmanager
def instance_lock(path):
    """Advisory, process-held lock. Never delete the marker, even after a crash."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                # Windows permits locking a region extending past EOF.
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise AlreadyRunning("Cannot acquire exclusive launcher lock") from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            # Also allow the launcher to be tested/used in a Linux terminal.
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise AlreadyRunning("Cannot acquire exclusive launcher lock") from exc
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def check_config(db, branch_code, device_code):
    if sys.version_info < (3, 12):
        raise StartupError("Python 3.12 or later is required")
    if not branch_code.strip() or not device_code.strip():
        raise StartupError("Branch and device codes are required")
    path = Path(db).expanduser().resolve()
    with closing(get_connection(path, read_only=True)) as conn:
        if not supports_attendance_schema(conn):
            raise StartupError("Unsupported schema version")
        device = conn.execute("""
            SELECT d.is_active, b.timezone FROM branches b JOIN devices d
              ON b.branch_id=d.branch_id
            WHERE b.branch_code=? AND d.device_code=?
        """, (branch_code, device_code)).fetchone()
        if device is None or not device["is_active"] or device["timezone"] != "Asia/Seoul":
            raise StartupError("Unknown branch/device, inactive device, or unsupported timezone")
        settings = SettingsRepository(conn)
        for key in ("duplicate_window_seconds", "review_session_max_seconds"):
            settings.positive_int(key)
    return path


def main(argv=None, *, cli_main=None, console_check=None, runtime_dir=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--branch-code", required=True)
    parser.add_argument("--device-code", required=True)
    parser.add_argument("--mode", choices=("HID", "TEST"), required=True)
    parser.add_argument("--no-sound", action="store_true")
    parser.add_argument("--backup-dir")
    parser.add_argument("--backup-interval-minutes", type=int)
    parser.add_argument("--backup-keep", type=int)
    parser.add_argument("--check", action="store_true", help="Read-only configuration preflight")
    args = parser.parse_args(argv)
    if ((args.backup_interval_minutes is not None and not 1 <= args.backup_interval_minutes <= 10080)
            or (args.backup_keep is not None and not 1 <= args.backup_keep <= 10000)):
        parser.error("backup interval: 1~10080 minutes; keep: 1~10000")

    # No device reads, database writes, or log initialization during preflight.
    try:
        db = check_config(args.db, args.branch_code, args.device_code)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print(f"STARTUP_CONFIG_ERROR ({type(exc).__name__}): check Python, database, branch, device and settings.",
              file=sys.stderr)
        return 2
    if args.check:
        print(f"STARTUP_CHECK_OK mode={args.mode} (no attendance recorded)")
        return 0

    if console_check is None:
        console_check = lambda: sys.stdin is not None and sys.stdin.isatty() and sys.stdout is not None and sys.stdout.isatty()
    if not console_check():
        print("STARTUP_CONSOLE_REQUIRED: use a visible interactive console; do not redirect input/output.",
              file=sys.stderr)
        return 3

    runtime = Path(runtime_dir) if runtime_dir is not None else ROOT / ".runtime"
    cli_args = [f"--db={db}", f"--branch-code={args.branch_code}",
                f"--device-code={args.device_code}", f"--log-dir={ROOT / 'logs'}"]
    if args.mode == "HID":
        cli_args.append("--hid")
    if args.no_sound:
        cli_args.append("--no-sound")
    if args.backup_dir is not None:
        cli_args.append(f"--backup-dir={Path(args.backup_dir).expanduser().resolve()}")
    if args.backup_interval_minutes is not None:
        cli_args.append(f"--backup-interval-minutes={args.backup_interval_minutes}")
    if args.backup_keep is not None:
        cli_args.append(f"--backup-keep={args.backup_keep}")

    from app.infrastructure.attendance_recovery import run_locked_cli, RecoveryRequired
    try:
        # Separate guards prevent another launcher in the same project (shared
        # rotating logs) or another copy of the project using the same DB.
        with instance_lock(runtime / "attendance.lock"):
            with instance_lock(db.with_name(db.name + ".rfid-launcher.lock")):
                if cli_main is None:
                    from attendance_cli import main as cli_main
                check_config(db, args.branch_code, args.device_code)
                return run_locked_cli(db, args.branch_code, args.device_code,
                                      lambda lifecycle: cli_main(cli_args, lifecycle=lifecycle))
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: close the other launcher before starting.", file=sys.stderr)
        return 4
    except RecoveryRequired:
        print("RECOVERY_REQUIRED: DB/로그 확인 후 관리자 복구 확인이 필요합니다.", file=sys.stderr)
        return 20
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        print("STARTUP_IO_ERROR: check files, permissions, DB and logs before restarting.", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
