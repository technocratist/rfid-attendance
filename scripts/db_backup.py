"""Create, list, verify or safely restore RFID SQLite backup bundles."""
import argparse
from pathlib import Path
import sqlite3
import sys

from app.database.connection import DEFAULT_DB_PATH
from app.services.backup_service import (
    BackupError, DEFAULT_KEEP, backup_root, create_snapshot,
    list_snapshots, restore_snapshot, verify_snapshot,
)


def _source_options(parser):
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--backup-dir", type=Path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    create = subs.add_parser("create", help="Create and verify an online backup now")
    _source_options(create)
    create.add_argument("--keep", type=int, default=DEFAULT_KEEP)
    listing = subs.add_parser("list", help="List completed backups (metadata only)")
    _source_options(listing)
    verify = subs.add_parser("verify", help="Check SHA-256, SQLite integrity and schema")
    verify.add_argument("--snapshot", type=Path, required=True)
    restore = subs.add_parser("restore", help="Restore to a NEW .db, never overwrite")
    restore.add_argument("--snapshot", type=Path, required=True)
    restore.add_argument("--target", type=Path, required=True)
    restore.add_argument("--confirm", action="store_true",
                         help="Confirm chosen snapshot and NEW destination")
    args = parser.parse_args(argv)
    try:
        if args.action == "create":
            result = create_snapshot(args.db, args.backup_dir, keep=args.keep)
            print("BACKUP_OK", result.snapshot.folder)
            print(f"bytes={result.snapshot.size_bytes} removed={result.removed}")
            if result.retention_errors:
                print("WARNING: retention/invalid snapshot count =", result.retention_errors,
                      file=sys.stderr)
                return 2
        elif args.action == "list":
            print("Backup folder:", backup_root(args.db, args.backup_dir))
            snapshots, suspicious = list_snapshots(args.db, args.backup_dir)
            for snapshot in snapshots:
                print(f"{snapshot.created_at}  {snapshot.size_bytes} bytes  {snapshot.folder}")
            print(f"completed={len(snapshots)} suspicious={suspicious} (metadata only; verify before restore)")
            if suspicious:
                return 2
        elif args.action == "verify":
            snapshot = verify_snapshot(args.snapshot)
            print("VERIFY_OK", snapshot.folder)
            print(f"created_at_utc={snapshot.created_at} bytes={snapshot.size_bytes}")
        else:
            if not args.confirm:
                parser.error("restore requires --confirm; existing DB files are never overwritten")
            target = restore_snapshot(args.snapshot, args.target)
            print("RESTORE_OK", target)
            print("Original DB unchanged. Review recovered data before switching the CLI/GUI DB path.")
        return 0
    except KeyboardInterrupt:
        print("BACKUP_INTERRUPTED: check output and verify any completed snapshot.", file=sys.stderr)
        return 130
    except (BackupError, OSError, sqlite3.Error, ValueError) as exc:
        # Avoid printing SQL values and paths embedded in exceptions.
        print(f"BACKUP_ERROR ({type(exc).__name__}): check paths, permissions, snapshot integrity, disk space and logs.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
