"""Additive v1 -> v2 DDL; execute statements individually in one transaction."""
ROLE_COLUMNS_SQL = (
    "ALTER TABLE admin_users ADD COLUMN role TEXT NOT NULL DEFAULT 'ADMIN' CHECK(role IN ('SUPER_ADMIN','ADMIN'))",
    "ALTER TABLE admin_users ADD COLUMN deleted_at INTEGER CHECK(deleted_at IS NULL OR deleted_at>=0)",
    "ALTER TABLE admin_users ADD COLUMN deleted_by TEXT REFERENCES admin_users(admin_id)",
)

ROLE_GUARDS_SQL = (
    """CREATE UNIQUE INDEX ux_single_super_admin ON admin_users(role)
       WHERE role='SUPER_ADMIN'""",
    """CREATE TRIGGER tr_admin_role_insert BEFORE INSERT ON admin_users
       BEGIN
         SELECT CASE WHEN EXISTS(SELECT 1 FROM admin_users
           WHERE admin_id=NEW.admin_id OR username=NEW.username COLLATE NOCASE)
           THEN RAISE(ABORT,'Administrator identity is reserved') END;
         SELECT CASE WHEN NEW.deleted_at IS NOT NULL OR NEW.deleted_by IS NOT NULL
           THEN RAISE(ABORT,'New administrator cannot be deleted') END;
         SELECT CASE WHEN NEW.role='SUPER_ADMIN' AND (NEW.is_active<>1 OR
           EXISTS(SELECT 1 FROM admin_users WHERE role='SUPER_ADMIN'))
           THEN RAISE(ABORT,'Single active super administrator required') END;
         SELECT CASE WHEN NEW.role='ADMIN' AND NOT EXISTS(
           SELECT 1 FROM admin_users WHERE role='SUPER_ADMIN' AND is_active=1)
           THEN RAISE(ABORT,'Register super administrator first') END;
       END""",
    """CREATE TRIGGER tr_admin_role_update BEFORE UPDATE ON admin_users
       BEGIN
         SELECT CASE WHEN NEW.role<>OLD.role
           THEN RAISE(ABORT,'Administrator role is immutable') END;
         SELECT CASE WHEN NEW.admin_id<>OLD.admin_id
           THEN RAISE(ABORT,'Administrator identity is immutable') END;
         SELECT CASE WHEN OLD.role='SUPER_ADMIN' AND
           (NEW.is_active<>1 OR NEW.deleted_at IS NOT NULL OR NEW.deleted_by IS NOT NULL)
           THEN RAISE(ABORT,'Super administrator is protected') END;
         SELECT CASE WHEN OLD.deleted_at IS NOT NULL AND (
           NEW.deleted_at IS NOT OLD.deleted_at OR NEW.deleted_by IS NOT OLD.deleted_by
           OR NEW.is_active<>0 OR NEW.username IS NOT OLD.username
           OR NEW.password_hash IS NOT OLD.password_hash OR NEW.display_name IS NOT OLD.display_name)
           THEN RAISE(ABORT,'Deleted administrator is immutable') END;
         SELECT CASE WHEN (NEW.deleted_at IS NULL)<>(NEW.deleted_by IS NULL)
           OR (NEW.deleted_at IS NOT NULL AND (NEW.is_active<>0 OR NOT EXISTS(
               SELECT 1 FROM admin_users WHERE admin_id=NEW.deleted_by
                AND role='SUPER_ADMIN' AND is_active=1)))
           THEN RAISE(ABORT,'Invalid administrator deletion state') END;
       END""",
    """CREATE TRIGGER tr_admin_no_delete BEFORE DELETE ON admin_users
       BEGIN
         SELECT RAISE(ABORT,'Physical administrator deletion is prohibited');
       END""",
)
