"""Additive v2 -> v3 employee schema. Existing rows are never rewritten."""

EMPLOYEE_COLUMNS_SQL = (
    """ALTER TABLE employees ADD COLUMN position TEXT
       CHECK(position IS NULL OR (length(trim(position)) BETWEEN 1 AND 80))""",
    """ALTER TABLE employees ADD COLUMN revision INTEGER NOT NULL DEFAULT 1
       CHECK(revision >= 1)""",
)

# SQLite date() alone historically accepted overflow days. The +0 days
# modifier normalizes them, and IS NOT also catches NULL invalid results.
INVALID_EMPLOYEE_INPUT = """(
    length(trim(NEW.employee_code)) NOT BETWEEN 1 AND 64
    OR NEW.employee_code <> trim(NEW.employee_code)
    OR length(trim(NEW.name)) NOT BETWEEN 1 AND 100
    OR length(NEW.hired_on) <> 10 OR NEW.hired_on < '0001-01-01'
    OR date(NEW.hired_on, '+0 days') IS NOT NEW.hired_on
    OR (NEW.resigned_on IS NOT NULL AND (
        length(NEW.resigned_on) <> 10 OR NEW.resigned_on < '0001-01-01'
        OR date(NEW.resigned_on, '+0 days') IS NOT NEW.resigned_on
        OR NEW.resigned_on < NEW.hired_on))
)"""

EMPLOYEE_GUARDS_SQL = (
    """CREATE UNIQUE INDEX ux_employee_branch_code_nocase
       ON employees(branch_id, employee_code COLLATE NOCASE)""",
    """CREATE INDEX ix_employee_branch_status_name
       ON employees(branch_id, status, name, employee_id)""",
    f"""CREATE TRIGGER tr_employee_v3_validate_insert BEFORE INSERT ON employees
        WHEN {INVALID_EMPLOYEE_INPUT} OR NEW.revision <> 1
        OR EXISTS(SELECT 1 FROM employees WHERE employee_id=NEW.employee_id
           OR (branch_id=NEW.branch_id AND employee_code=NEW.employee_code COLLATE NOCASE))
        BEGIN SELECT RAISE(ABORT,'Invalid employee data'); END""",
    f"""CREATE TRIGGER tr_employee_v3_validate_update BEFORE UPDATE ON employees
        WHEN {INVALID_EMPLOYEE_INPUT}
        BEGIN SELECT RAISE(ABORT,'Invalid employee data'); END""",
    """CREATE TRIGGER tr_employee_v3_identity_revision BEFORE UPDATE ON employees
       WHEN NEW.employee_id IS NOT OLD.employee_id OR NEW.branch_id IS NOT OLD.branch_id
         OR NEW.created_at IS NOT OLD.created_at OR NEW.revision <> OLD.revision + 1
       BEGIN SELECT RAISE(ABORT,'Employee identity is immutable; increment revision'); END""",
)
