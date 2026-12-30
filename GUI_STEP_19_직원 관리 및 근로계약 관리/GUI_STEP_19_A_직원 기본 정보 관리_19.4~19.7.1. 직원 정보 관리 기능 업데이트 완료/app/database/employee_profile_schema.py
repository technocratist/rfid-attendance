"""Additive v3 -> v4 employee profile and soft-deletion schema."""
PROFILE_COLUMNS_SQL = (
    """ALTER TABLE employees ADD COLUMN workplace_code TEXT
       CHECK(workplace_code IS NULL OR workplace_code IN ('SS_GN1','SS_GN2','BT_GN1','BT_GN2'))""",
    """ALTER TABLE employees ADD COLUMN deleted_at INTEGER CHECK(deleted_at IS NULL OR deleted_at > 0)""",
    """ALTER TABLE employees ADD COLUMN deleted_by TEXT REFERENCES admin_users(admin_id)""",
)
PROFILE_GUARDS_SQL = (
    """CREATE INDEX ix_employee_visible ON employees(branch_id,deleted_at,employee_code)""",
    """CREATE TRIGGER tr_employee_v4_insert BEFORE INSERT ON employees
       WHEN NEW.deleted_at IS NOT NULL OR NEW.deleted_by IS NOT NULL
       BEGIN SELECT RAISE(ABORT,'New employee cannot be deleted'); END""",
    """CREATE TRIGGER tr_employee_v4_delete_state BEFORE UPDATE ON employees
       WHEN OLD.deleted_at IS NOT NULL OR OLD.deleted_by IS NOT NULL
         OR ((NEW.deleted_at IS NULL) <> (NEW.deleted_by IS NULL))
         OR (NEW.deleted_at IS NOT NULL AND (
              NEW.status='ACTIVE'
              OR NOT EXISTS (SELECT 1 FROM admin_users WHERE admin_id=NEW.deleted_by AND is_active=1 AND deleted_at IS NULL)
              OR EXISTS (SELECT 1 FROM attendance_records WHERE branch_id=OLD.branch_id
                         AND employee_id=OLD.employee_id AND check_out_at IS NULL AND status<>'VOID')
              OR EXISTS (SELECT 1 FROM card_assignments WHERE branch_id=OLD.branch_id
                         AND employee_id=OLD.employee_id AND returned_at IS NULL)))
       BEGIN SELECT RAISE(ABORT,'Invalid employee deletion state'); END""",
    """CREATE TRIGGER tr_employee_v4_no_delete BEFORE DELETE ON employees
       BEGIN SELECT RAISE(ABORT,'Physical employee deletion prohibited'); END""",
)
