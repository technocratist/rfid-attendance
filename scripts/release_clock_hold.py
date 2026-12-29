"""Operator-only recovery. Stop attendance CLI first; review suspect scans manually."""
import argparse
from contextlib import closing
import sqlite3
import sys

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.infrastructure.system_clock import capture_clock
from app.repositories.clock_state_repository import ClockStateRepository
from app.repositories.attendance_event_repository import AttendanceEventRepository
from app.models.audit import AuditActor
from app.services.audit_service import AuditService


def release(conn, branch_code, device_code, reason, *, now=None):
    """Record operator acknowledgement; never rewrite attendance events/records."""
    reason = reason.strip()
    if not reason:
        raise ValueError("Recovery reason is required")
    if conn.in_transaction:
        raise RuntimeError("Recovery requires its own transaction")
    if not supports_attendance_schema(conn):
        raise RuntimeError("Unsupported schema")
    conn.execute('BEGIN IMMEDIATE')
    try:
        device = conn.execute("""
            SELECT d.device_id,b.branch_id FROM devices d JOIN branches b
              ON b.branch_id=d.branch_id WHERE b.branch_code=? AND d.device_code=?
        """, (branch_code, device_code)).fetchone()
        if device is None:
            raise ValueError("Unknown device")
        d,b = device['device_id'],device['branch_id']
        state = ClockStateRepository(conn,d)
        hold = state.get_hold()
        if hold is None:
            raise ValueError("No clock hold exists")
        latest = AttendanceEventRepository(conn).latest_local_device_time(b,d)
        wall = capture_clock()[0] if now is None else now
        if latest is not None and wall < latest:
            raise RuntimeError("Clock is still behind the last non-SUSPECT event")
        audit = AuditService(conn,b,AuditActor.system())
        with audit.track("app_settings",state.key,"CLOCK_HOLD_RELEASE",reason):
            state.clear()
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',required=True)
    p.add_argument('--branch-code',required=True)
    p.add_argument('--device-code',required=True)
    p.add_argument('--reason',required=True)
    p.add_argument('--confirm-checked',action='store_true',
                   help='Confirm CLI stopped, clock checked, and suspect attendance reviewed')
    a=p.parse_args(argv)
    if not a.confirm_checked:
        p.error('Stop CLI, check clock and review suspect scans, then confirm')
    try:
        with closing(get_connection(a.db)) as conn:
            release(conn,a.branch_code,a.device_code,a.reason)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"Recovery refused: {exc}",file=sys.stderr)
        return 1
    print("Clock hold released; restart attendance CLI. Quality remains LOCAL.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
