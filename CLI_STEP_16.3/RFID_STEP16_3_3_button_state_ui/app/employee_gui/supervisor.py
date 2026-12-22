"""Employee GUI lifecycle: one supervisor, one DB-owning worker."""
from contextlib import closing, contextmanager
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from app.database.connection import get_connection
from app.infrastructure.cli_deployment import CrashJournal
from app.infrastructure.logging_config import KSTFormatter
from scripts.recovery_status import inspect
from scripts.windows_autostart import AlreadyRunning, instance_lock

DUPLICATE, CONTROLLED_FAILURE, STARTUP_FAILURE, RECOVERY_REQUIRED = 4, 10, 11, 20
STOP_CODES = {0, 130, -2, 0xC000013A, -1073741510, DUPLICATE,
              CONTROLLED_FAILURE, STARTUP_FAILURE, RECOVERY_REQUIRED}


def worker_command(config, *, acknowledge=False, no_sound=False, no_auto_backup=False):
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        entry = Path(__file__).resolve().parents[2] / "attendance_gui.py"
        command = [sys.executable, "-u", str(entry)]
    command += ["--config", str(config.path), "--worker",
                "--worker-config-sha256", config.fingerprint]
    if acknowledge:
        command.append("--ack-recovery")
    if no_sound:
        command.append("--no-sound")
    if no_auto_backup:
        command.append("--no-auto-backup")
    return command


@contextmanager
def supervisor_log(config):
    config.logs.mkdir(parents=True, exist_ok=True)
    logger = logging.Logger("rfid_gui_supervisor")
    handler = RotatingFileHandler(config.logs / "gui_supervisor.log", maxBytes=1024*1024,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(KSTFormatter("%(asctime)s | %(levelname)s | %(message)s"))
    logger.addHandler(handler)
    try:
        yield logger
    finally:
        logger.removeHandler(handler)
        handler.close()


def supervise(config, *, acknowledge=False, no_sound=False, no_auto_backup=False,
              spawn=subprocess.Popen, sleep=time.sleep):
    """Retry only unexpected worker exits; never restart intentional exits."""
    try:
        with instance_lock(config.runtime_lock), instance_lock(config.logs / ".supervisor.lock"), supervisor_log(config) as log:
            # Check for orphan GUI worker or another project using same DB.
            # The actual worker acquires and owns this lock before DB access.
            with instance_lock(config.db_lock):
                if CrashJournal(config.journal).read() == "IN_FLIGHT" and not acknowledge:
                    log.error("RECOVERY_REQUIRED: previous tag needs review")
                    print("RECOVERY_REQUIRED: 이전 태그의 DB/로그 확인 후 --ack-recovery로 실행하세요.", file=sys.stderr)
                    return RECOVERY_REQUIRED
            if acknowledge:
                log.warning("OPERATOR_RECOVERY_ACK_REQUESTED (first worker only)")
            for attempt in range(config.restart_limit + 1):
                log.info("GUI_WORKER_START attempt=%d", attempt + 1)
                child = spawn(worker_command(config, acknowledge=acknowledge and attempt == 0,
                                             no_sound=no_sound, no_auto_backup=no_auto_backup),
                              cwd=config.path.parent)
                log.info("GUI_WORKER_PID pid=%s", child.pid)
                interrupted = False
                while True:
                    try:
                        code = child.wait()
                        break
                    except KeyboardInterrupt:
                        # Same Windows console receives Ctrl+C in the worker.
                        # Do not terminate a worker with an active transaction.
                        interrupted = True
                        print("GUI 정상 종료 대기 중. 처리 중인 기록은 강제 취소하지 않습니다.")
                log.info("GUI_WORKER_EXIT code=%s interrupted=%s", code, interrupted)
                if code == RECOVERY_REQUIRED:
                    log.error("RECOVERY_REQUIRED: DB/log review before restart")
                if interrupted:
                    return RECOVERY_REQUIRED if code == RECOVERY_REQUIRED else 130
                if code in STOP_CODES:
                    return code if 0 <= code < 256 else 130
                # Check crash marker before relaunch. No replay; an ambiguous
                # transaction must be reviewed explicitly even if SQLite is OK.
                with instance_lock(config.db_lock):
                    if CrashJournal(config.journal).read() == "IN_FLIGHT":
                        log.error("RECOVERY_REQUIRED: abnormal exit during tag")
                        print("RECOVERY_REQUIRED: 태그 처리 중 비정상 종료. DB/로그 확인 후 --ack-recovery로 실행하세요.", file=sys.stderr)
                        return RECOVERY_REQUIRED
                if attempt == config.restart_limit:
                    log.error("GUI_RESTART_LIMIT_REACHED")
                    print("GUI 자동 재실행 제한 도달. 시스템 로그를 확인하세요.", file=sys.stderr)
                    return CONTROLLED_FAILURE
                log.warning("GUI_WORKER_CRASH_RESTART delay=%d", config.restart_delay)
                print(f"GUI 비정상 종료 · {config.restart_delay}초 후 재실행 (버튼 선택 초기화)")
                sleep(config.restart_delay)
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: 기존 CLI 또는 직원용 GUI를 정상 종료해주세요.", file=sys.stderr)
        return DUPLICATE
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        print("SUPERVISOR_ERROR: DB/복구 저널/로그/설정을 확인하세요.", file=sys.stderr)
        return STARTUP_FAILURE


def diagnose(config):
    """Read-only DB diagnostic and crash marker, with a coherent DB lock."""
    try:
        with instance_lock(config.db_lock):
            with closing(get_connection(config.db, read_only=True)) as conn:
                code, report = inspect(conn, config.branch, config.device)
            report["packaged_recovery_state"] = CrashJournal(config.journal).read()
            report["operator_review_required"] = report["packaged_recovery_state"] == "IN_FLIGHT"
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return RECOVERY_REQUIRED if report["operator_review_required"] else code
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: 진단 전 실행 중인 출퇴근 프로그램을 종료하세요.", file=sys.stderr)
        return DUPLICATE
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        print("RECOVERY_CHECK_FAILED: DB 및 복구 저널을 확인하세요.", file=sys.stderr)
        return STARTUP_FAILURE
