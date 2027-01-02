"""v12. Half-open policy periods. Preserve v11 wage IDs and overlap triggers."""
import re

FIELDS = {
    "source_title":"TEXT",
    "verified_on":"TEXT",
    "note":"TEXT NOT NULL DEFAULT ''",
    "revision":"INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1)",
    "updated_by":"TEXT REFERENCES admin_users(admin_id)",
    "updated_at":"INTEGER",
    "previous_rule_id":"TEXT REFERENCES minimum_wages(wage_rule_id)",
}
DDL = [f"ALTER TABLE minimum_wages ADD COLUMN {k} {v}" for k,v in FIELDS.items()]
DDL += [
    """CREATE TABLE minimum_wage_versions(
        wage_rule_id TEXT NOT NULL REFERENCES minimum_wages(wage_rule_id),
        revision INTEGER NOT NULL, effective_from TEXT NOT NULL, effective_to TEXT NOT NULL,
        hourly_wage_krw INTEGER NOT NULL, source_url TEXT NOT NULL, source_title TEXT,
        verified_on TEXT, note TEXT NOT NULL, updated_by TEXT REFERENCES admin_users(admin_id),
        recorded_at INTEGER NOT NULL, previous_rule_id TEXT,
        PRIMARY KEY(wage_rule_id,revision)) STRICT""",
    """CREATE TABLE incentive_policies(
        policy_id TEXT PRIMARY KEY, branch_id TEXT NOT NULL REFERENCES branches(branch_id),
        policy_name TEXT NOT NULL CHECK(length(trim(policy_name))>0),
        revision INTEGER NOT NULL CHECK(revision>=1),
        previous_id TEXT REFERENCES incentive_policies(policy_id),
        effective_from TEXT NOT NULL CHECK(date(effective_from,'+0 days') IS effective_from),
        effective_to TEXT CHECK(effective_to>effective_from AND date(effective_to,'+0 days') IS effective_to),
        amount_per_hour_krw INTEGER NOT NULL CHECK(amount_per_hour_krw>0),
        enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),
        conditions_json TEXT NOT NULL CHECK(json_valid(conditions_json)),
        created_by TEXT NOT NULL REFERENCES admin_users(admin_id),
        created_at INTEGER NOT NULL DEFAULT(unixepoch()), UNIQUE(branch_id,effective_from)) STRICT""",
    """CREATE TABLE attendance_incentives(
        incentive_id TEXT PRIMARY KEY, employee_id TEXT NOT NULL REFERENCES employees(employee_id),
        policy_id TEXT REFERENCES incentive_policies(policy_id),
        period_start TEXT NOT NULL, period_end TEXT NOT NULL CHECK(period_end>period_start),
        revision INTEGER NOT NULL CHECK(revision>=1),
        eligibility TEXT NOT NULL CHECK(eligibility IN('ELIGIBLE','INELIGIBLE','REVIEW')),
        eligible_seconds INTEGER CHECK(eligible_seconds>=0),
        amount_krw INTEGER CHECK(amount_krw>=0),
        input_snapshot_json TEXT NOT NULL CHECK(json_valid(input_snapshot_json)),
        reason TEXT NOT NULL,created_at INTEGER NOT NULL DEFAULT(unixepoch()),
        UNIQUE(employee_id,period_start,period_end,revision)) STRICT""",
    """CREATE TABLE payroll_policy_snapshots(
        snapshot_id TEXT PRIMARY KEY, wage_rule_id TEXT, wage_revision INTEGER,
        policy_id TEXT REFERENCES incentive_policies(policy_id),
        allowance_id TEXT REFERENCES weekly_allowances(allowance_id),
        incentive_id TEXT REFERENCES attendance_incentives(incentive_id),
        item_id TEXT REFERENCES payroll_items(item_id),
        snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),
        created_at INTEGER NOT NULL DEFAULT(unixepoch()),
        CHECK((wage_rule_id IS NULL)=(wage_revision IS NULL)),
        CHECK(wage_rule_id IS NOT NULL OR policy_id IS NOT NULL),
        CHECK(allowance_id IS NOT NULL OR incentive_id IS NOT NULL OR item_id IS NOT NULL),
        FOREIGN KEY(wage_rule_id,wage_revision) REFERENCES minimum_wage_versions(wage_rule_id,revision)) STRICT""",
    "CREATE INDEX ix_policy_final_period ON payroll(period_start,period_end) WHERE status='FINAL'",
    "CREATE INDEX ix_policy_incentive_employee ON attendance_incentives(employee_id,period_start)",
    """INSERT INTO minimum_wage_versions SELECT wage_rule_id,revision,effective_from,effective_to,
        hourly_wage_krw,source_url,source_title,verified_on,note,updated_by,created_at,previous_rule_id
        FROM minimum_wages""",
    """CREATE TRIGGER tr_wage_require_source BEFORE INSERT ON minimum_wages
        WHEN coalesce(length(trim(NEW.source_title)),0)=0 OR length(trim(NEW.source_url))=0
          OR NEW.verified_on IS NULL OR date(NEW.verified_on,'+0 days') IS NOT NEW.verified_on
        BEGIN SELECT RAISE(ABORT,'source required'); END""",
    """CREATE TRIGGER tr_wage_keep BEFORE DELETE ON minimum_wages
        BEGIN SELECT RAISE(ABORT,'retain wage history'); END""",
]
for table in ("minimum_wage_versions","payroll_policy_snapshots"):
    for op in ("UPDATE","DELETE"):
        DDL.append(f"""CREATE TRIGGER tr_{table}_{op} BEFORE {op} ON {table}
            BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END""")
for op in ("INSERT","UPDATE"):
    extra = "" if op=="INSERT" else "AND p.policy_id<>OLD.policy_id"
    DDL.append(f"""CREATE TRIGGER tr_incentive_period_{op} BEFORE {op} ON incentive_policies
        WHEN EXISTS(SELECT 1 FROM incentive_policies p WHERE p.branch_id=NEW.branch_id {extra}
          AND (NEW.effective_to IS NULL OR p.effective_from<NEW.effective_to)
          AND (p.effective_to IS NULL OR NEW.effective_from<p.effective_to))
        BEGIN SELECT RAISE(ABORT,'incentive period overlap'); END""")
    if op=="INSERT":
        invalid="NEW.revision<>1 OR EXISTS(SELECT 1 FROM minimum_wages WHERE wage_rule_id=NEW.wage_rule_id)"
        lock="p.period_start<NEW.effective_to AND NEW.effective_from<p.period_end"
    else:
        invalid="""NEW.revision<>OLD.revision+1 OR NEW.wage_rule_id<>OLD.wage_rule_id
          OR NEW.effective_from<>OLD.effective_from OR NEW.created_at<>OLD.created_at
          OR NEW.previous_rule_id IS NOT OLD.previous_rule_id"""
        lock="""(p.period_start<max(OLD.effective_to,NEW.effective_to) AND NEW.effective_from<p.period_end
              AND (OLD.hourly_wage_krw<>NEW.hourly_wage_krw
                   OR (OLD.effective_to<>NEW.effective_to AND min(OLD.effective_to,NEW.effective_to)<p.period_end)))"""
    DDL.append(f"""CREATE TRIGGER tr_wage_check_{op} BEFORE {op} ON minimum_wages
        WHEN {invalid} OR date(NEW.effective_from,'+0 days') IS NOT NEW.effective_from
          OR date(NEW.effective_to,'+0 days') IS NOT NEW.effective_to
          OR NEW.updated_by IS NULL OR NEW.updated_at IS NULL
          OR EXISTS(SELECT 1 FROM payroll p WHERE p.status='FINAL' AND {lock})
        BEGIN SELECT RAISE(ABORT,'invalid or locked wage policy'); END""")
    DDL.append(f"""CREATE TRIGGER tr_wage_history_{op} AFTER {op} ON minimum_wages
        BEGIN INSERT INTO minimum_wage_versions VALUES(NEW.wage_rule_id,NEW.revision,
          NEW.effective_from,NEW.effective_to,NEW.hourly_wage_krw,NEW.source_url,
          NEW.source_title,NEW.verified_on,NEW.note,NEW.updated_by,NEW.updated_at,NEW.previous_rule_id); END""")

OBJECTS={m[1]:sql for sql in DDL if (m:=re.match(r"CREATE (?:TABLE|INDEX|TRIGGER) (\w+)",sql))}


def complete(conn):
    columns={r[1] for r in conn.execute("PRAGMA table_info(minimum_wages)")}
    actual=dict(conn.execute("SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL"))
    return (FIELDS.keys()<=columns and {"minimum_wage_overlap_insert","minimum_wage_overlap_update"}<=actual.keys()
            and all(" ".join(actual.get(k,"").split())==" ".join(sql.split()) for k,sql in OBJECTS.items()))
