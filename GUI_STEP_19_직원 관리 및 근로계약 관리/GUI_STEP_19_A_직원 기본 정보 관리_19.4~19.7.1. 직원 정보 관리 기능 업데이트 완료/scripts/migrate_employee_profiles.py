"""STEP 19.7.1: migrate an existing offline v3 SQLite database to v4."""
import argparse
import sqlite3
import sys

from app.database.admin_roles_migration import MigrationError
from app.database.employee_profile_migration import check_migration, migrate


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Existing database file")
    parser.add_argument("--backup", help="New, non-existing .db backup path")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Read-only preflight")
    mode.add_argument("--apply", action="store_true",
                      help="Confirm CLI, employee GUI and admin GUI are stopped")
    args = parser.parse_args(argv)
    if args.check and args.backup:
        parser.error("--backup is available only with --apply")
    try:
        if args.check:
            version, count = check_migration(args.db)
            print(f"MIGRATION_CHECK_OK schema={version} employees={count} (no migration)")
        else:
            result = migrate(args.db, backup=args.backup)
            print(f"{'MIGRATION_OK' if result.migrated else 'ALREADY_MIGRATED'} schema=4 employees={result.employee_count}")
            if result.backup:
                print(f"PRE_MIGRATION_BACKUP={result.backup}")
        return 0
    except (MigrationError, sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
        print("MIGRATION_ERROR: " + (str(exc) if isinstance(exc, MigrationError) else
              "DB 상태·잠금·파일 권한을 확인하세요. 생성된 백업은 보존됩니다."), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
