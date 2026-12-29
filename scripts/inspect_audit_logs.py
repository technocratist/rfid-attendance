"""Read-only audit diagnostic for a trusted local operator.

DB file access is the authorization boundary for this standalone script.
No login/authentication is provided here. Metadata only by default.
"""
import argparse
from contextlib import closing
import json
import sqlite3
import sys
from dataclasses import asdict

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema
from app.infrastructure.system_clock import local_datetime
from app.models.audit import AuditActor
from app.services.audit_service import AuditService


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True)
    p.add_argument("--branch-code", required=True)
    p.add_argument("--table")
    p.add_argument("--target-id")
    p.add_argument("--action")
    p.add_argument("--admin-id", help="Filter by actor ID (not administrator authentication)")
    p.add_argument("--actor-type", choices=["ADMIN","SYSTEM"])
    p.add_argument("--start-at", type=int, help="UTC Unix seconds, inclusive")
    p.add_argument("--end-at", type=int, help="UTC Unix seconds, exclusive")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--details", action="store_true", help="Include private audit reason and snapshots")
    args = p.parse_args(argv)
    try:
        with closing(get_connection(args.db,read_only=True)) as conn:
            if not supports_attendance_schema(conn):
                raise RuntimeError("Unsupported schema")
            branch = conn.execute("SELECT branch_id FROM branches WHERE branch_code=?", (args.branch_code,)).fetchone()
            if branch is None:
                raise ValueError("Unknown branch")
            audit = AuditService(conn,branch["branch_id"],AuditActor.system())
            rows = audit.list_logs(target_table=args.table,target_id=args.target_id,
                action=args.action,admin_id=args.admin_id,actor_type=args.actor_type,
                start_at=args.start_at,end_at=args.end_at,limit=args.limit,offset=args.offset)
            for row in rows:
                data = asdict(row)
                data["created_kst"] = local_datetime(row.created_at).isoformat()
                for key in ("before_json","after_json","reason"):
                    if not args.details:
                        data.pop(key)
                # Keep historical JSON snapshots unchanged; do not echo arbitrary
                # values via raw terminal control characters.
                print(json.dumps(data,ensure_ascii=False))
    except (OSError, sqlite3.Error, RuntimeError, ValueError, OverflowError):
        print("Audit lookup failed. Check DB, branch, filters and access rights.",file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
