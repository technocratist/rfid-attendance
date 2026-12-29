"""Read-only post-failure SQLite diagnostic. Never resumes or repairs attendance."""
import argparse
from contextlib import closing
import json
import sqlite3
import sys

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.repositories.clock_state_repository import ClockStateRepository


def inspect(conn, branch_code, device_code, limit=20):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Limit must be 1..100")
    if conn.execute("PRAGMA query_only").fetchone()[0] != 1:
        raise RuntimeError("Read-only connection required")
    if conn.in_transaction:
        raise RuntimeError("Diagnostic requires its own read transaction")
    conn.execute("BEGIN")
    try:
        if not supports_attendance_schema(conn):
            raise RuntimeError("Unsupported schema version")
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        integrity_ok = len(integrity) == 1 and integrity[0][0] == "ok"
        report = {"integrity_ok": integrity_ok, "foreign_key_violations": None}
        if not integrity_ok:
            return 1, report
        report["foreign_key_violations"] = sum(1 for _ in conn.execute("PRAGMA foreign_key_check"))
        if report["foreign_key_violations"]:
            return 1, report
        device = conn.execute("""
            SELECT b.branch_id,d.device_id,d.is_active,b.timezone FROM branches b
            JOIN devices d ON d.branch_id=b.branch_id
            WHERE b.branch_code=? AND d.device_code=?
        """, (branch_code, device_code)).fetchone()
        if device is None:
            raise ValueError("Unknown branch or device")
        branch, terminal = device["branch_id"], device["device_id"]
        held = ClockStateRepository(conn, terminal).get_hold() is not None
        events = conn.execute("""
            SELECT event_id,tagged_at,input_source,outcome,clock_quality
            FROM attendance_events WHERE branch_id=? AND device_id=?
            ORDER BY tagged_at DESC,event_id DESC LIMIT ?
        """, (branch, terminal, limit)).fetchall()
        unclosed = conn.execute("""
            SELECT count(*) FROM attendance_records
            WHERE branch_id=? AND check_out_at IS NULL AND status<>'VOID'
        """, (branch,)).fetchone()[0]
        records = conn.execute("""
            SELECT record_id, work_date, status, check_in_at, check_out_at,
                   check_in_event_id, check_out_event_id, revision
            FROM attendance_records WHERE branch_id=?
            ORDER BY updated_at DESC,record_id DESC LIMIT ?
        """, (branch, limit)).fetchall()
        report.update({
            "device_active": bool(device["is_active"]),
            "timezone_supported": device["timezone"] == "Asia/Seoul",
            "clock_hold": held,
            "branch_unclosed_sessions": unclosed,
            "device_recent_events": [dict(row) for row in events],
            "branch_recent_records": [dict(row) for row in records],
            "restart_authorized": False,
        })
        return (3 if held or not report["device_active"] or not report["timezone_supported"] else 0), report
    finally:
        conn.rollback()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--branch-code", required=True)
    parser.add_argument("--device-code", required=True)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        with closing(get_connection(args.db, read_only=True)) as conn:
            code, report = inspect(conn, args.branch_code, args.device_code, args.limit)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        print("RECOVERY_CHECK_FAILED: check DB, schema, branch, device and permissions.",
              file=sys.stderr)
        return 2
    # No raw UID, employee name, pay data or free-text reasons in this output.
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("Read-only diagnostic; compare DB, logs and staff evidence before resuming.",
          file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
