"""STEP16.2 console entry point: external config, supervisor and worker."""
import argparse
import json
from contextlib import closing, contextmanager
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from app.database.connection import get_connection
from app.infrastructure.cli_deployment import (
    Config, CrashJournal, DeploymentError, VERSION, default_config_path, load_config,
)
from app.services.backup_service import SCHEMA_FILE
from app.infrastructure.logging_config import KSTFormatter
from scripts.windows_autostart import instance_lock, AlreadyRunning, check_config
from scripts.recovery_status import inspect

CONTROLLED_FAILURE = 10
STARTUP_FAILURE = 11
RECOVERY_REQUIRED = 20
DUPLICATE = 4
# Windows STATUS_CONTROL_C_EXIT may be represented signed or unsigned.
STOP_CODES = {0, 130, 0xC000013A, -1073741510, CONTROLLED_FAILURE,
              STARTUP_FAILURE, RECOVERY_REQUIRED, DUPLICATE}


def console_available():
    return bool(sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty())


def preflight(config):
    # Schema SQL is a read-only application resource used by STEP14 validation;
    # it is not the SQLite data file. PyInstaller's spec bundles only this SQL.
    if not SCHEMA_FILE.is_file():
        raise DeploymentError("Bundled schema resource missing")
    check_config(config.db, config.branch, config.device)


def recovery_check(config):
    with closing(get_connection(config.db, read_only=True)) as conn:
        code, report = inspect(conn, config.branch, config.device)
    if code != 0:
        raise DeploymentError("Recovery diagnostic not healthy (clock hold/device/DB); review required")
    if not report["integrity_ok"] or report["foreign_key_violations"]:
        raise DeploymentError("Database integrity verification failed")


@contextmanager
def supervisor_log(config):
    config.logs.mkdir(parents=True, exist_ok=True)
    logger = logging.Logger("rfid_cli_supervisor")
    handler = RotatingFileHandler(config.logs / "supervisor.log", maxBytes=1024*1024,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(KSTFormatter("%(asctime)s | %(levelname)s | %(message)s"))
    logger.addHandler(handler)
    try:
        yield logger
    finally:
        logger.removeHandler(handler)
        handler.close()


def worker(config, *, acknowledge=False, cli_main=None):
    """Worker alone owns the DB lock, including if the supervisor dies."""
    try:
        with instance_lock(config.db_lock):
            # Check again while holding the same DB lock used by STEP15.
            preflight(config)
            journal = CrashJournal(config.journal)
            prior = journal.read()
            if prior == "IN_FLIGHT" and not acknowledge:
                print("RECOVERY_REQUIRED: 태그 처리 중 중단된 가능성이 있습니다. 입력을 차단합니다. DB/로그 확인 후 관리자 복구 확인이 필요합니다.", file=sys.stderr)
                return RECOVERY_REQUIRED
            if prior in ("IN_FLIGHT", "IDLE", "BOOTING") or acknowledge:
                try:
                    recovery_check(config)
                except (OSError, sqlite3.Error, RuntimeError, ValueError):
                    print("RECOVERY_REQUIRED: DB/시각 진단을 확인하세요. 자동 태그 처리를 시작하지 않습니다.", file=sys.stderr)
                    return RECOVERY_REQUIRED
                print("RECOVERY_CHECK_OK: 무결성 및 단말 검사 완료. 이전 태그는 자동 재입력하지 않습니다.")
            # Do not overwrite an ambiguous prior state until an explicit
            # operator acknowledgement and diagnostic succeeded.
            journal.write("BOOTING")
            if cli_main is None:
                from attendance_cli import main as cli_main
            code = cli_main(config.cli_args(), lifecycle=journal.write)
            if code in (0,130):
                if journal.read() != "IN_FLIGHT":
                    journal.write("CLEAN")
                else:
                    # Ctrl+C or similar during processing: next launch blocks.
                    print("RECOVERY_REQUIRED: 종료 전 태그 저장 상태 확인 필요.", file=sys.stderr)
                    return RECOVERY_REQUIRED
                return code
            # Existing CLI's handled failure (including unknown COMMIT) is not
            # a crash that can be retried unconditionally. Keep the journal.
            return CONTROLLED_FAILURE
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: 다른 CLI가 같은 DB를 사용 중입니다.", file=sys.stderr)
        return DUPLICATE
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print(f"STARTUP_ERROR ({type(exc).__name__}): 설정/DB/복구 상태를 확인하세요.", file=sys.stderr)
        return STARTUP_FAILURE


def worker_command(config, *, acknowledge=False):
    if getattr(sys,"frozen",False):
        command = [sys.executable]
    else:
        command = [sys.executable, "-u", str(Path(__file__).resolve())]
    command += ["--config", str(config.path), "--worker", "--worker-config-sha256", config.fingerprint]
    if acknowledge:
        command.append("--ack-recovery")
    return command


def _wait(proc):
    interrupted = False
    # Parent and child share the visible console and receive Ctrl+C. Do not
    # forcibly terminate a child during a possibly active DB transaction.
    while True:
        try:
            return proc.wait(), interrupted
        except KeyboardInterrupt:
            interrupted = True
            print("종료 요청: 실행 중인 CLI가 정상 종료되기를 기다립니다.")


def supervise(config, *, acknowledge=False, spawn=subprocess.Popen, sleep=time.sleep):
    try:
        with instance_lock(config.runtime_lock), instance_lock(config.logs / ".supervisor.lock"), supervisor_log(config) as log:
            preflight(config)
            for attempt in range(config.restart_limit+1):
                # No input buffering, no automatic replay, no background console.
                log.info("WORKER_START attempt=%d", attempt+1)
                child = spawn(worker_command(config, acknowledge=acknowledge and attempt==0),
                              cwd=config.path.parent)
                log.info("WORKER_PID pid=%s", child.pid)
                code, interrupted = _wait(child)
                log.info("WORKER_EXIT code=%s interrupted=%s", code, interrupted)
                if interrupted:
                    return 130
                if code == RECOVERY_REQUIRED:
                    log.error("RECOVERY_REQUIRED: inspect DB and operator approval")
                elif code == CONTROLLED_FAILURE:
                    log.error("CONTROLLED_FAILURE: check attendance/error logs")
                if code in STOP_CODES:
                    return 0 if code == 0 else code if 0 < code < 256 else 130
                if attempt >= config.restart_limit:
                    log.error("RESTART_LIMIT_REACHED")
                    print("자동 재실행 제한 도달. 로그 및 DB 확인 후 다시 실행하세요.", file=sys.stderr)
                    return CONTROLLED_FAILURE
                log.warning("WORKER_CRASH_RESTART delay=%d", config.restart_delay)
                print(f"CLI 비정상 종료. {config.restart_delay}초 후 재실행합니다. 이전 태그는 자동 재입력하지 않습니다.")
                sleep(config.restart_delay)
            return CONTROLLED_FAILURE
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: 이미 실행 중입니다.", file=sys.stderr)
        return DUPLICATE
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        print(f"SUPERVISOR_ERROR ({type(exc).__name__}): 로그, DB, 설정을 확인하세요.", file=sys.stderr)
        return STARTUP_FAILURE


def self_test():
    """No external configuration or files required: packaged import/resource smoke."""
    import io
    from rich.console import Console
    from app.cli.rich_output import RichPresentation
    from app.models.attendance_result import AttendanceResult
    from attendance_cli import main as _attendance_main
    from app.infrastructure.attendance_alert_worker import AttendanceAlertWorker  # frozen import smoke only
    if os.name == "nt":
        import winsound  # required by the existing beep player, no beep emitted
    if sqlite3.sqlite_version_info < (3, 38, 0):
        raise DeploymentError("SQLite 3.38+ required")
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        if conn.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise DeploymentError("Bundled schema resource invalid")
    output = io.StringIO()
    console = Console(file=output, force_terminal=True, color_system="standard",
                      legacy_windows=False, no_color=False)
    RichPresentation(console).show_result(AttendanceResult("demo", "CHECK_IN", 0))
    if "출근 완료" not in output.getvalue() or "\x1b[" not in output.getvalue():
        raise DeploymentError("Rich output smoke failed")
    print(f"SELF_TEST_OK SQLite={sqlite3.sqlite_version} Rich=OK schema=1")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version",action="version",version=f"RFID CLI STEP {VERSION}")
    parser.add_argument("--config",type=Path,default=default_config_path())
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument("--check",action="store_true",help="Read-only config/DB preflight")
    actions.add_argument("--diagnose",action="store_true",help="Read-only recovery diagnosis")
    actions.add_argument("--self-test",action="store_true",help="Check bundled imports and schema without external DB")
    parser.add_argument("--ack-recovery",action="store_true",
                        help="Operator confirms records/logs checked; not authentication")
    parser.add_argument("--worker",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--worker-config-sha256",help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.self_test:
            return self_test()
        config = load_config(args.config)
        if args.check:
            preflight(config)
            print(f"STARTUP_CHECK_OK mode={config.mode} (no attendance recorded)")
            return 0
        if args.diagnose:
            with closing(get_connection(config.db, read_only=True)) as conn:
                code, report = inspect(conn, config.branch, config.device)
            report["packaged_recovery_state"] = CrashJournal(config.journal).read()
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return code
        if not console_available():
            print("STARTUP_CONSOLE_REQUIRED: visible interactive console required.",file=sys.stderr)
            return STARTUP_FAILURE
        if args.worker:
            if args.worker_config_sha256 != config.fingerprint:
                print("CLI_CONFIG_CHANGED: restart supervisor using the current configuration.",file=sys.stderr)
                return STARTUP_FAILURE
            return worker(config, acknowledge=args.ack_recovery)
        return supervise(config, acknowledge=args.ack_recovery)
    except (DeploymentError,ImportError,OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print(f"CLI_CONFIG_ERROR ({type(exc).__name__}): {exc if isinstance(exc, DeploymentError) else 'check configuration and database'}",file=sys.stderr)
        return STARTUP_FAILURE


if __name__ == "__main__":
    raise SystemExit(main())
