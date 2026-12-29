"""STEP 18.8.1: explicitly migrate an existing offline v1 DB to v2."""
import argparse
import sqlite3
import sys

from app.database.admin_roles_migration import migrate, check_migration, MigrationError


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True)
    p.add_argument("--super-admin", help="Existing active username; omit only for an empty admin table")
    p.add_argument("--branch-code", help="Audit branch; required if multiple branches")
    p.add_argument("--backup", help="New, non-existing backup .db path (default: beside source)")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Read-only migration preflight")
    mode.add_argument("--apply", action="store_true",
                      help="Confirm all attendance/admin processes are stopped; perform migration")
    args = p.parse_args(argv)
    try:
        if args.check:
            version, count = check_migration(args.db, super_admin=args.super_admin, branch_code=args.branch_code)
            print(f"MIGRATION_CHECK_OK schema={version} administrators={count} (no migration)")
            return 0
        result = migrate(args.db, super_admin=args.super_admin, branch_code=args.branch_code, backup=args.backup)
    except (MigrationError, RuntimeError, OSError, sqlite3.Error, ValueError) as exc:
        print("MIGRATION_ERROR: "+(str(exc) if isinstance(exc, MigrationError) else
              "DB 상태·잠금·파일 권한 및 마이그레이션 설정을 확인하세요. 생성된 백업은 보존됩니다."),
              file=sys.stderr)
        return 1
    if result.migrated:
        print(f"MIGRATION_OK schema=2 administrators={result.account_count}")
        print(f"PRE_MIGRATION_BACKUP={result.backup}")
    else:
        print(f"ALREADY_MIGRATED schema=2 administrators={result.account_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
