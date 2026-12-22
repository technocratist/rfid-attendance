"""Shared recovery gate for the CLI and employee GUI (caller holds DB lock)."""
from contextlib import closing
import sqlite3

from app.database.connection import get_connection
from app.infrastructure.cli_deployment import CrashJournal, DeploymentError
from scripts.recovery_status import inspect


class RecoveryRequired(DeploymentError):
    pass


def verify_start(db, branch, device, *, acknowledge=False):
    journal = CrashJournal(db.with_name(db.name + ".rfid-cli-recovery.json"))
    prior = journal.read()
    if prior == "IN_FLIGHT" and not acknowledge:
        raise RecoveryRequired("RECOVERY_REQUIRED: inspect previous in-flight attendance")
    if prior in ("IN_FLIGHT", "IDLE", "BOOTING") or acknowledge:
        try:
            with closing(get_connection(db, read_only=True)) as conn:
                code, report = inspect(conn, branch, device)
            if code != 0 or not report["integrity_ok"] or report["foreign_key_violations"]:
                raise RecoveryRequired("RECOVERY_REQUIRED: DB/clock inspection failed")
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            raise RecoveryRequired("RECOVERY_REQUIRED: DB/clock inspection failed") from exc
    return journal


def run_locked_cli(db, branch, device, invoke):
    """Legacy/direct CLI under the same DB lock; never clear unknown results."""
    journal = verify_start(db, branch, device)
    journal.write("BOOTING")
    code = invoke(journal.write)
    if journal.read() == "IN_FLIGHT":
        raise RecoveryRequired("RECOVERY_REQUIRED: last tag needs administrator review")
    if code in (0, 130):
        journal.write("CLEAN")
    return code
