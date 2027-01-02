-- RFID Attendance / SQLite schema v12 (STEP 24.1 PART 1)
-- New EMPTY database only. SQLite >= 3.38.0. Runtime sets these per connection.
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA busy_timeout = 5000;
BEGIN IMMEDIATE;

CREATE TABLE branches (
    branch_id TEXT PRIMARY KEY,
    branch_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    timezone TEXT NOT NULL DEFAULT 'Asia/Seoul',
    currency TEXT NOT NULL DEFAULT 'KRW' CHECK(currency = 'KRW'),
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;

CREATE TABLE devices (
    device_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL REFERENCES branches(branch_id),
    device_code TEXT NOT NULL,
    name TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(branch_id, device_code), UNIQUE(device_id, branch_id)
) STRICT;

CREATE TABLE admin_users (
    admin_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;

CREATE TABLE employees (
    employee_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL REFERENCES branches(branch_id),
    employee_code TEXT NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    phone TEXT,
    hired_on TEXT NOT NULL,
    resigned_on TEXT,
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','INACTIVE','RESIGNED')),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(branch_id, employee_code), UNIQUE(employee_id, branch_id),
    CHECK(resigned_on IS NULL OR resigned_on >= hired_on),
    CHECK(status <> 'RESIGNED' OR resigned_on IS NOT NULL)
) STRICT;

CREATE TABLE rfid_cards (
    card_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL REFERENCES branches(branch_id),
    uid TEXT NOT NULL CHECK(length(uid) BETWEEN 1 AND 128),
    card_number TEXT NOT NULL CHECK(length(trim(card_number)) > 0),
    status TEXT NOT NULL DEFAULT 'ENABLED' CHECK(status IN ('ENABLED','DISABLED','LOST','DAMAGED','DEFECTIVE','RETIRED')),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(branch_id, uid), UNIQUE(card_id, branch_id)
) STRICT;
-- Retired/lost physical cards remain in history; a replacement can reuse sticker number.
CREATE UNIQUE INDEX uq_card_live_number ON rfid_cards(branch_id, card_number)
    WHERE status IN ('ENABLED','DISABLED');

CREATE TABLE card_assignments (
    assignment_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    assigned_at INTEGER NOT NULL DEFAULT (unixepoch()),
    returned_at INTEGER,
    assigned_by TEXT NOT NULL REFERENCES admin_users(admin_id),
    returned_by TEXT REFERENCES admin_users(admin_id),
    return_reason TEXT,
    UNIQUE(assignment_id, branch_id),
    FOREIGN KEY(card_id, branch_id) REFERENCES rfid_cards(card_id, branch_id),
    FOREIGN KEY(employee_id, branch_id) REFERENCES employees(employee_id, branch_id),
    CHECK(returned_at IS NULL OR returned_at >= assigned_at),
    CHECK((returned_at IS NULL AND returned_by IS NULL AND return_reason IS NULL)
       OR (returned_at IS NOT NULL AND returned_by IS NOT NULL AND length(trim(coalesce(return_reason,''))) > 0))
) STRICT;
CREATE UNIQUE INDEX uq_assignment_active_card ON card_assignments(card_id) WHERE returned_at IS NULL;
CREATE UNIQUE INDEX uq_assignment_active_employee ON card_assignments(employee_id) WHERE returned_at IS NULL;
CREATE INDEX ix_assignment_employee_history ON card_assignments(employee_id, assigned_at);

CREATE TABLE attendance_events (
    event_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    assignment_id TEXT,
    raw_uid TEXT NOT NULL,
    normalized_uid TEXT,
    tagged_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    clock_quality TEXT NOT NULL DEFAULT 'LOCAL' CHECK(clock_quality IN ('LOCAL','SUSPECT','VERIFIED')),
    input_source TEXT NOT NULL DEFAULT 'HID' CHECK(input_source IN ('HID','MANUAL_TEST')),
    outcome TEXT NOT NULL CHECK(outcome IN ('CHECK_IN','CHECK_OUT','DUPLICATE','UNREGISTERED','INACTIVE','REVIEW','INVALID')),
    reason TEXT,
    UNIQUE(event_id, branch_id),
    FOREIGN KEY(device_id, branch_id) REFERENCES devices(device_id, branch_id),
    FOREIGN KEY(assignment_id, branch_id) REFERENCES card_assignments(assignment_id, branch_id),
    CHECK(outcome NOT IN ('CHECK_IN','CHECK_OUT') OR assignment_id IS NOT NULL),
    CHECK(input_source <> 'MANUAL_TEST' OR outcome IN ('REVIEW','INVALID'))
) STRICT;
CREATE INDEX ix_event_device_uid_time ON attendance_events(device_id, normalized_uid, tagged_at);
CREATE INDEX ix_event_branch_time ON attendance_events(branch_id, tagged_at);
CREATE INDEX ix_event_assignment ON attendance_events(assignment_id, tagged_at);

CREATE TABLE attendance_records (
    record_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    work_date TEXT NOT NULL,
    check_in_at INTEGER NOT NULL,
    check_out_at INTEGER,
    check_in_event_id TEXT UNIQUE,
    check_out_event_id TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','COMPLETED','REVIEW','VOID')),
    review_reason TEXT,
    confirmed_at INTEGER,
    confirmed_by TEXT REFERENCES admin_users(admin_id),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    UNIQUE(record_id, branch_id, employee_id),
    FOREIGN KEY(employee_id, branch_id) REFERENCES employees(employee_id, branch_id),
    FOREIGN KEY(check_in_event_id, branch_id) REFERENCES attendance_events(event_id, branch_id),
    FOREIGN KEY(check_out_event_id, branch_id) REFERENCES attendance_events(event_id, branch_id),
    CHECK(check_out_at IS NULL OR check_out_at > check_in_at),
    CHECK(check_out_event_id IS NULL OR check_out_at IS NOT NULL),
    CHECK(status <> 'OPEN' OR check_out_at IS NULL),
    CHECK(status <> 'COMPLETED' OR check_out_at IS NOT NULL),
    CHECK(status NOT IN ('REVIEW','VOID') OR length(trim(coalesce(review_reason,''))) > 0),
    CHECK(check_in_event_id IS NULL OR check_out_event_id IS NULL OR check_in_event_id <> check_out_event_id),
    CHECK((confirmed_at IS NULL AND confirmed_by IS NULL) OR
      (confirmed_at IS NOT NULL AND confirmed_by IS NOT NULL AND status = 'COMPLETED'))
) STRICT;
CREATE UNIQUE INDEX uq_employee_open_session ON attendance_records(employee_id)
    WHERE check_out_at IS NULL AND status <> 'VOID';
CREATE INDEX ix_records_employee_date ON attendance_records(employee_id, work_date, check_in_at);
CREATE INDEX ix_records_branch_date ON attendance_records(branch_id, work_date);
CREATE INDEX ix_records_review ON attendance_records(branch_id, status) WHERE status IN ('OPEN','REVIEW');

CREATE TABLE attendance_event_reviews (
    review_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES attendance_events(event_id),
    record_id TEXT REFERENCES attendance_records(record_id),
    admin_id TEXT NOT NULL REFERENCES admin_users(admin_id),
    resolution TEXT NOT NULL CHECK(resolution IN ('LINKED','IGNORED','REOPENED','NOTE')),
    reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;
CREATE INDEX ix_event_reviews ON attendance_event_reviews(event_id, created_at);

CREATE TABLE break_records (
    break_id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL REFERENCES attendance_records(record_id),
    start_at INTEGER,
    end_at INTEGER,
    duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0),
    source TEXT NOT NULL CHECK(source IN ('MANUAL','TAG','CONFIRMED_SCHEDULE')),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    CHECK((start_at IS NULL AND end_at IS NULL) OR
      (start_at IS NOT NULL AND end_at IS NOT NULL AND end_at > start_at
       AND duration_seconds = end_at - start_at))
) STRICT;
CREATE INDEX ix_break_record ON break_records(record_id, start_at);

CREATE TABLE employment_terms (
    term_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    hourly_wage_krw INTEGER NOT NULL CHECK(hourly_wage_krw > 0),
    schedule_type TEXT NOT NULL CHECK(schedule_type IN ('FIXED','VARIABLE')),
    weekly_contract_seconds INTEGER CHECK(weekly_contract_seconds IS NULL OR weekly_contract_seconds BETWEEN 0 AND 144000),
    weekly_contract_days INTEGER CHECK(weekly_contract_days IS NULL OR weekly_contract_days BETWEEN 1 AND 7),
    normal_worker_days_per_week INTEGER CHECK(normal_worker_days_per_week IS NULL OR normal_worker_days_per_week BETWEEN 1 AND 7),
    week_start_weekday INTEGER NOT NULL DEFAULT 0 CHECK(week_start_weekday BETWEEN 0 AND 6),
    weekly_rest_weekday INTEGER CHECK(weekly_rest_weekday IS NULL OR weekly_rest_weekday BETWEEN 0 AND 6),
    note TEXT,
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    daily_scheduled_seconds INTEGER CHECK(daily_scheduled_seconds IS NULL OR daily_scheduled_seconds BETWEEN 1 AND 86400),
    daily_break_seconds INTEGER CHECK(daily_break_seconds IS NULL OR daily_break_seconds BETWEEN 0 AND 86399),
    conditions_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(conditions_confirmed IN (0,1)),
    UNIQUE(employee_id, effective_from),
    CHECK(effective_to IS NULL OR effective_to > effective_from),
    CHECK(schedule_type <> 'FIXED' OR (weekly_contract_seconds IS NOT NULL AND weekly_contract_days IS NOT NULL))
) STRICT;

CREATE TABLE work_schedules (
    schedule_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    work_date TEXT NOT NULL,
    start_at INTEGER NOT NULL,
    end_at INTEGER NOT NULL,
    planned_break_seconds INTEGER NOT NULL DEFAULT 0 CHECK(planned_break_seconds >= 0),
    contracted_seconds INTEGER NOT NULL CHECK(contracted_seconds >= 0),
    schedule_kind TEXT NOT NULL DEFAULT 'CONTRACTED' CHECK(schedule_kind IN ('CONTRACTED','EXTRA')),
    status TEXT NOT NULL DEFAULT 'PLANNED' CHECK(status IN ('PLANNED','CANCELLED')),
    note TEXT,
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    CHECK(end_at > start_at),
    CHECK(planned_break_seconds <= end_at - start_at),
    CHECK(contracted_seconds <= end_at - start_at - planned_break_seconds),
    CHECK(schedule_kind <> 'EXTRA' OR contracted_seconds = 0)
) STRICT;
CREATE INDEX ix_schedule_employee_date ON work_schedules(employee_id, work_date);

-- Explicit daily assessment for absence/leave; no tag alone is not a confirmed absence.
CREATE TABLE work_day_status (
    day_status_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    work_date TEXT NOT NULL,
    day_type TEXT NOT NULL CHECK(day_type IN ('CONTRACTED','EXTRA','OFF','WEEKLY_REST','HOLIDAY')),
    attendance_status TEXT NOT NULL DEFAULT 'PENDING' CHECK(attendance_status IN
        ('PENDING','WORKED','ABSENT','APPROVED_LEAVE','PAID_LEAVE','NOT_REQUIRED','REVIEW')),
    counts_as_attended INTEGER CHECK(counts_as_attended IN (0,1)),
    reason TEXT,
    reviewed_at INTEGER,
    reviewed_by TEXT REFERENCES admin_users(admin_id),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(employee_id, work_date),
    CHECK((reviewed_at IS NULL AND reviewed_by IS NULL) OR
       (reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL)),
    CHECK(attendance_status NOT IN ('PENDING','REVIEW') OR counts_as_attended IS NULL)
) STRICT;

CREATE TABLE minimum_wages (
    wage_rule_id TEXT PRIMARY KEY,
    effective_from TEXT NOT NULL UNIQUE,
    effective_to TEXT NOT NULL,
    hourly_wage_krw INTEGER NOT NULL CHECK(hourly_wage_krw > 0),
    source_url TEXT NOT NULL,
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    CHECK(effective_to > effective_from)
) STRICT;

CREATE TABLE weekly_allowances (
    allowance_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    week_start TEXT NOT NULL,
    week_end TEXT NOT NULL,
    rest_date TEXT,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    avg_contract_seconds INTEGER CHECK(avg_contract_seconds >= 0),
    contracted_days INTEGER CHECK(contracted_days >= 0),
    attended_days INTEGER CHECK(attended_days >= 0),
    eligibility TEXT NOT NULL CHECK(eligibility IN ('ELIGIBLE','INELIGIBLE','REVIEW')),
    paid_seconds INTEGER CHECK(paid_seconds >= 0),
    hourly_wage_krw INTEGER CHECK(hourly_wage_krw > 0),
    amount_krw INTEGER CHECK(amount_krw >= 0),
    rule_version TEXT NOT NULL,
    input_snapshot_json TEXT NOT NULL CHECK(json_valid(input_snapshot_json)),
    reason TEXT NOT NULL,
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(employee_id, week_start, revision),
    CHECK(week_end = date(week_start,'+7 days')),
    CHECK(rest_date IS NULL OR (rest_date >= week_start AND rest_date < week_end)),
    CHECK(attended_days IS NULL OR contracted_days IS NULL OR attended_days <= contracted_days),
    CHECK(eligibility <> 'ELIGIBLE' OR (paid_seconds IS NOT NULL AND hourly_wage_krw IS NOT NULL AND amount_krw IS NOT NULL)),
    CHECK(eligibility <> 'INELIGIBLE' OR (paid_seconds IS 0 AND amount_krw IS 0)),
    CHECK(eligibility <> 'REVIEW' OR amount_krw IS NULL)
) STRICT;

CREATE TABLE payroll (
    payroll_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision >= 1),
    supersedes_payroll_id TEXT REFERENCES payroll(payroll_id),
    status TEXT NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT','FINAL')),
    calc_rule_version TEXT NOT NULL,
    input_snapshot_json TEXT NOT NULL CHECK(json_valid(input_snapshot_json)),
    gross_amount_krw INTEGER NOT NULL DEFAULT 0 CHECK(gross_amount_krw >= 0),
    deduction_amount_krw INTEGER NOT NULL DEFAULT 0 CHECK(deduction_amount_krw >= 0),
    net_amount_krw INTEGER NOT NULL DEFAULT 0,
    finalized_at INTEGER,
    finalized_by TEXT REFERENCES admin_users(admin_id),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(employee_id, period_start, period_end, revision),
    UNIQUE(payroll_id, branch_id, employee_id),
    FOREIGN KEY(employee_id, branch_id) REFERENCES employees(employee_id, branch_id),
    CHECK(period_end > period_start),
    CHECK(net_amount_krw = gross_amount_krw - deduction_amount_krw),
    CHECK(net_amount_krw >= 0),
    CHECK((status = 'DRAFT' AND finalized_at IS NULL AND finalized_by IS NULL)
       OR (status = 'FINAL' AND finalized_at IS NOT NULL AND finalized_by IS NOT NULL)),
    CHECK((revision = 1 AND supersedes_payroll_id IS NULL) OR
       (revision > 1 AND supersedes_payroll_id IS NOT NULL))
) STRICT;
CREATE INDEX ix_payroll_employee_period ON payroll(employee_id, period_start, period_end);

CREATE TABLE payroll_items (
    item_id TEXT PRIMARY KEY,
    payroll_id TEXT NOT NULL REFERENCES payroll(payroll_id),
    item_type TEXT NOT NULL CHECK(item_type IN
       ('BASE','WEEKLY_HOLIDAY','NIGHT_PREMIUM','OVERTIME_PREMIUM','HOLIDAY_PREMIUM','PAID_LEAVE','OTHER_EARNING','DEDUCTION','EARNING_ADJUSTMENT','DEDUCTION_ADJUSTMENT')),
    category TEXT NOT NULL CHECK(category IN ('EARNING','DEDUCTION')),
    description TEXT NOT NULL,
    source_record_id TEXT REFERENCES attendance_records(record_id),
    source_allowance_id TEXT REFERENCES weekly_allowances(allowance_id),
    units_seconds INTEGER CHECK(units_seconds >= 0),
    hourly_wage_krw INTEGER CHECK(hourly_wage_krw > 0),
    rate_basis_points INTEGER CHECK(rate_basis_points >= 0),
    amount_krw INTEGER NOT NULL,
    calculation_json TEXT NOT NULL CHECK(json_valid(calculation_json)),
    CHECK((item_type IN ('DEDUCTION','DEDUCTION_ADJUSTMENT') AND category = 'DEDUCTION')
       OR (item_type NOT IN ('DEDUCTION','DEDUCTION_ADJUSTMENT') AND category = 'EARNING')),
    CHECK(item_type IN ('EARNING_ADJUSTMENT','DEDUCTION_ADJUSTMENT') OR amount_krw >= 0),
    CHECK(source_record_id IS NULL OR source_allowance_id IS NULL)
) STRICT;
CREATE INDEX ix_item_payroll ON payroll_items(payroll_id);

CREATE TABLE audit_logs (
    audit_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL REFERENCES branches(branch_id),
    admin_id TEXT REFERENCES admin_users(admin_id),
    actor_type TEXT NOT NULL CHECK(actor_type IN ('ADMIN','SYSTEM')),
    action TEXT NOT NULL,
    target_table TEXT NOT NULL,
    target_id TEXT NOT NULL,
    before_json TEXT CHECK(before_json IS NULL OR json_valid(before_json)),
    after_json TEXT CHECK(after_json IS NULL OR json_valid(after_json)),
    reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    CHECK((actor_type = 'ADMIN' AND admin_id IS NOT NULL) OR (actor_type = 'SYSTEM' AND admin_id IS NULL))
) STRICT;
CREATE INDEX ix_audit_target ON audit_logs(target_table, target_id, created_at);

CREATE TABLE app_settings (
    setting_key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK(json_valid(value_json)),
    note TEXT,
    updated_at INTEGER NOT NULL DEFAULT (unixepoch())
) STRICT;

-- Reserved for Project B. No automatic enqueue or network activity in local-only v1.
CREATE TABLE sync_outbox (
    outbox_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL REFERENCES branches(branch_id),
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    entity_revision INTEGER NOT NULL CHECK(entity_revision >= 1),
    operation TEXT NOT NULL CHECK(operation IN ('UPSERT','VOID')),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','SYNCED','FAILED','CONFLICT')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    next_attempt_at INTEGER,
    synced_at INTEGER,
    last_error TEXT,
    UNIQUE(branch_id, entity_type, entity_id, entity_revision),
    CHECK(status <> 'SYNCED' OR synced_at IS NOT NULL)
) STRICT;
CREATE INDEX ix_outbox_pending ON sync_outbox(status, next_attempt_at);

-- Original event, review and audit records are append-only under normal SQL access.
CREATE TRIGGER attendance_events_no_update BEFORE UPDATE ON attendance_events
BEGIN SELECT RAISE(ABORT,'RFID raw event is immutable'); END;
CREATE TRIGGER attendance_events_no_delete BEFORE DELETE ON attendance_events
BEGIN SELECT RAISE(ABORT,'RFID raw event is immutable'); END;
CREATE TRIGGER event_reviews_no_update BEFORE UPDATE ON attendance_event_reviews
BEGIN SELECT RAISE(ABORT,'event review is immutable'); END;
CREATE TRIGGER event_reviews_no_delete BEFORE DELETE ON attendance_event_reviews
BEGIN SELECT RAISE(ABORT,'event review is immutable'); END;
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_logs
BEGIN SELECT RAISE(ABORT,'audit log is immutable'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_logs
BEGIN SELECT RAISE(ABORT,'audit log is immutable'); END;

-- Keep payroll inputs and final snapshots. Corrections use a new payroll revision.
CREATE TRIGGER payroll_final_no_update BEFORE UPDATE ON payroll WHEN OLD.status = 'FINAL'
BEGIN SELECT RAISE(ABORT,'final payroll is immutable'); END;
CREATE TRIGGER payroll_final_no_delete BEFORE DELETE ON payroll WHEN OLD.status = 'FINAL'
BEGIN SELECT RAISE(ABORT,'final payroll is immutable'); END;
CREATE TRIGGER payroll_draft_insert BEFORE INSERT ON payroll WHEN NEW.status <> 'DRAFT'
BEGIN SELECT RAISE(ABORT,'create payroll as DRAFT first'); END;
CREATE TRIGGER payroll_item_no_insert BEFORE INSERT ON payroll_items
WHEN EXISTS(SELECT 1 FROM payroll WHERE payroll_id = NEW.payroll_id AND status = 'FINAL')
BEGIN SELECT RAISE(ABORT,'final payroll items are immutable'); END;
CREATE TRIGGER payroll_item_no_update BEFORE UPDATE ON payroll_items
WHEN EXISTS(SELECT 1 FROM payroll WHERE payroll_id IN (OLD.payroll_id,NEW.payroll_id) AND status = 'FINAL')
BEGIN SELECT RAISE(ABORT,'final payroll items are immutable'); END;
CREATE TRIGGER payroll_item_no_delete BEFORE DELETE ON payroll_items
WHEN EXISTS(SELECT 1 FROM payroll WHERE payroll_id = OLD.payroll_id AND status = 'FINAL')
BEGIN SELECT RAISE(ABORT,'final payroll items are immutable'); END;
CREATE TRIGGER payroll_validate_final BEFORE UPDATE OF status ON payroll
WHEN NEW.status = 'FINAL'
BEGIN
  SELECT CASE WHEN NEW.gross_amount_krw <> coalesce((SELECT sum(amount_krw) FROM payroll_items WHERE payroll_id = NEW.payroll_id AND category = 'EARNING'),0)
       OR NEW.deduction_amount_krw <> coalesce((SELECT sum(amount_krw) FROM payroll_items WHERE payroll_id = NEW.payroll_id AND category = 'DEDUCTION'),0)
    THEN RAISE(ABORT,'payroll totals do not match items') END;
  SELECT CASE WHEN NEW.revision > 1 AND NOT EXISTS(
    SELECT 1 FROM payroll p WHERE p.payroll_id = NEW.supersedes_payroll_id AND p.employee_id = NEW.employee_id
      AND p.branch_id = NEW.branch_id AND p.period_start = NEW.period_start AND p.period_end = NEW.period_end
      AND p.revision = NEW.revision-1 AND p.status = 'FINAL')
    THEN RAISE(ABORT,'invalid prior final payroll revision') END;
END;

-- Stable identity and non-overlapping effective date intervals.
CREATE TRIGGER cards_identity_no_update BEFORE UPDATE ON rfid_cards
WHEN OLD.uid <> NEW.uid OR OLD.branch_id <> NEW.branch_id
BEGIN SELECT RAISE(ABORT,'create a new physical card for a different UID'); END;
CREATE TRIGGER assignment_identity_no_update BEFORE UPDATE ON card_assignments
WHEN OLD.card_id <> NEW.card_id OR OLD.employee_id <> NEW.employee_id OR OLD.branch_id <> NEW.branch_id
  OR OLD.assigned_at <> NEW.assigned_at OR OLD.returned_at IS NOT NULL
BEGIN SELECT RAISE(ABORT,'card assignment history is immutable after return'); END;
CREATE TRIGGER assignment_valid_insert BEFORE INSERT ON card_assignments
BEGIN
  SELECT CASE WHEN NEW.returned_at IS NULL AND NOT EXISTS(
    SELECT 1 FROM rfid_cards c JOIN employees e ON e.branch_id=c.branch_id
       WHERE c.card_id=NEW.card_id AND e.employee_id=NEW.employee_id
       AND c.status='ENABLED' AND e.status='ACTIVE')
    THEN RAISE(ABORT,'active employee and enabled card required') END;
  SELECT CASE WHEN EXISTS(SELECT 1 FROM card_assignments a
    WHERE (a.card_id=NEW.card_id OR a.employee_id=NEW.employee_id)
      AND NEW.assigned_at < coalesce(a.returned_at,9223372036854775807)
      AND a.assigned_at < coalesce(NEW.returned_at,9223372036854775807))
    THEN RAISE(ABORT,'assignment periods overlap') END;
END;
CREATE TRIGGER cards_close_assignment_first BEFORE UPDATE OF status ON rfid_cards
WHEN NEW.status IN ('LOST','DAMAGED','DEFECTIVE','RETIRED')
  AND EXISTS(SELECT 1 FROM card_assignments WHERE card_id=OLD.card_id AND returned_at IS NULL)
BEGIN SELECT RAISE(ABORT,'return assignment before invalidating card'); END;
CREATE TRIGGER employee_close_assignment_first BEFORE UPDATE OF status ON employees
WHEN NEW.status='RESIGNED' AND EXISTS(SELECT 1 FROM card_assignments WHERE employee_id=OLD.employee_id AND returned_at IS NULL)
BEGIN SELECT RAISE(ABORT,'return assignment before resignation'); END;

CREATE TRIGGER employment_terms_overlap_insert BEFORE INSERT ON employment_terms
WHEN EXISTS(SELECT 1 FROM employment_terms t WHERE t.employee_id=NEW.employee_id
  AND NEW.effective_from < coalesce(t.effective_to,'9999-12-31')
  AND t.effective_from < coalesce(NEW.effective_to,'9999-12-31'))
BEGIN SELECT RAISE(ABORT,'employment term periods overlap'); END;
CREATE TRIGGER employment_terms_overlap_update BEFORE UPDATE ON employment_terms
WHEN EXISTS(SELECT 1 FROM employment_terms t WHERE t.employee_id=NEW.employee_id AND t.term_id<>OLD.term_id
  AND NEW.effective_from < coalesce(t.effective_to,'9999-12-31')
  AND t.effective_from < coalesce(NEW.effective_to,'9999-12-31'))
BEGIN SELECT RAISE(ABORT,'employment term periods overlap'); END;
CREATE TRIGGER minimum_wage_overlap_insert BEFORE INSERT ON minimum_wages
WHEN EXISTS(SELECT 1 FROM minimum_wages w WHERE NEW.effective_from<w.effective_to AND w.effective_from<NEW.effective_to)
BEGIN SELECT RAISE(ABORT,'minimum wage periods overlap'); END;
CREATE TRIGGER minimum_wage_overlap_update BEFORE UPDATE ON minimum_wages
WHEN EXISTS(SELECT 1 FROM minimum_wages w WHERE w.wage_rule_id<>OLD.wage_rule_id
  AND NEW.effective_from<w.effective_to AND w.effective_from<NEW.effective_to)
BEGIN SELECT RAISE(ABORT,'minimum wage periods overlap'); END;

-- Sessions may cross midnight, but cannot overlap for the same employee.
CREATE TRIGGER attendance_no_overlap_insert BEFORE INSERT ON attendance_records
WHEN NEW.status<>'VOID' AND EXISTS(SELECT 1 FROM attendance_records r
  WHERE r.employee_id=NEW.employee_id AND r.status<>'VOID'
  AND NEW.check_in_at<coalesce(r.check_out_at,9223372036854775807)
  AND r.check_in_at<coalesce(NEW.check_out_at,9223372036854775807))
BEGIN SELECT RAISE(ABORT,'employee attendance sessions overlap'); END;
CREATE TRIGGER attendance_no_overlap_update BEFORE UPDATE ON attendance_records
WHEN NEW.status<>'VOID' AND EXISTS(SELECT 1 FROM attendance_records r
  WHERE r.employee_id=NEW.employee_id AND r.record_id<>OLD.record_id AND r.status<>'VOID'
  AND NEW.check_in_at<coalesce(r.check_out_at,9223372036854775807)
  AND r.check_in_at<coalesce(NEW.check_out_at,9223372036854775807))
BEGIN SELECT RAISE(ABORT,'employee attendance sessions overlap'); END;
CREATE TRIGGER attendance_no_delete BEFORE DELETE ON attendance_records
BEGIN SELECT RAISE(ABORT,'void attendance rather than deleting'); END;
CREATE TRIGGER attendance_identity_guard BEFORE UPDATE ON attendance_records
WHEN OLD.employee_id<>NEW.employee_id OR OLD.branch_id<>NEW.branch_id
BEGIN SELECT RAISE(ABORT,'void incorrect employee record and create replacement'); END;
CREATE TRIGGER attendance_confirmed_edit_guard BEFORE UPDATE ON attendance_records
WHEN OLD.confirmed_at IS NOT NULL AND (
  NEW.work_date<>OLD.work_date OR NEW.check_in_at<>OLD.check_in_at OR NEW.check_out_at IS NOT OLD.check_out_at
  OR NEW.check_in_event_id IS NOT OLD.check_in_event_id OR NEW.check_out_event_id IS NOT OLD.check_out_event_id
  OR NEW.status<>OLD.status)
BEGIN SELECT RAISE(ABORT,'unconfirm before changing confirmed attendance'); END;

-- Breaks must fit within their closed session and cannot overlap when timed.
CREATE TRIGGER break_validate_insert BEFORE INSERT ON break_records
BEGIN
  SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=NEW.record_id
    AND r.confirmed_at IS NULL AND r.status<>'VOID' AND r.check_out_at IS NOT NULL
    AND (NEW.start_at IS NULL OR (NEW.start_at>=r.check_in_at AND NEW.end_at<=r.check_out_at))
    AND NEW.duration_seconds+coalesce((SELECT sum(duration_seconds) FROM break_records WHERE record_id=NEW.record_id),0)<=r.check_out_at-r.check_in_at)
    THEN RAISE(ABORT,'break exceeds session or session is not editable') END;
  SELECT CASE WHEN NEW.start_at IS NOT NULL AND EXISTS(SELECT 1 FROM break_records b
    WHERE b.record_id=NEW.record_id AND b.start_at IS NOT NULL AND NEW.start_at<b.end_at AND b.start_at<NEW.end_at)
    THEN RAISE(ABORT,'timed breaks overlap') END;
END;
CREATE TRIGGER break_validate_update BEFORE UPDATE ON break_records
BEGIN
  SELECT CASE WHEN OLD.record_id<>NEW.record_id THEN RAISE(ABORT,'break record cannot change session') END;
  SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=NEW.record_id
    AND r.confirmed_at IS NULL AND r.status<>'VOID' AND r.check_out_at IS NOT NULL
    AND (NEW.start_at IS NULL OR (NEW.start_at>=r.check_in_at AND NEW.end_at<=r.check_out_at))
    AND NEW.duration_seconds+coalesce((SELECT sum(duration_seconds) FROM break_records WHERE record_id=NEW.record_id AND break_id<>OLD.break_id),0)<=r.check_out_at-r.check_in_at)
    THEN RAISE(ABORT,'break exceeds session or session is not editable') END;
  SELECT CASE WHEN NEW.start_at IS NOT NULL AND EXISTS(SELECT 1 FROM break_records b
    WHERE b.record_id=NEW.record_id AND b.break_id<>OLD.break_id AND b.start_at IS NOT NULL AND NEW.start_at<b.end_at AND b.start_at<NEW.end_at)
    THEN RAISE(ABORT,'timed breaks overlap') END;
END;
CREATE TRIGGER break_validate_delete BEFORE DELETE ON break_records
WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=OLD.record_id AND r.confirmed_at IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'unconfirm before changing breaks'); END;
CREATE TRIGGER attendance_break_bounds_update BEFORE UPDATE OF check_in_at,check_out_at ON attendance_records
WHEN EXISTS(SELECT 1 FROM break_records b WHERE b.record_id=OLD.record_id)
BEGIN
  SELECT CASE WHEN NEW.check_out_at IS NULL
     OR NEW.check_out_at-NEW.check_in_at < (SELECT sum(duration_seconds) FROM break_records WHERE record_id=OLD.record_id)
     OR EXISTS(SELECT 1 FROM break_records b WHERE b.record_id=OLD.record_id AND b.start_at IS NOT NULL
          AND (b.start_at<NEW.check_in_at OR b.end_at>NEW.check_out_at))
  THEN RAISE(ABORT,'existing breaks no longer fit revised session') END;
END;

CREATE TRIGGER attendance_event_link_insert BEFORE INSERT ON attendance_records
BEGIN
  SELECT CASE WHEN NEW.check_in_event_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM attendance_events ev JOIN card_assignments a ON a.assignment_id=ev.assignment_id
      WHERE ev.event_id=NEW.check_in_event_id AND a.employee_id=NEW.employee_id AND ev.outcome='CHECK_IN')
    THEN RAISE(ABORT,'check-in evidence does not match employee or direction') END;
  SELECT CASE WHEN NEW.check_out_event_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM attendance_events ev JOIN card_assignments a ON a.assignment_id=ev.assignment_id
      WHERE ev.event_id=NEW.check_out_event_id AND a.employee_id=NEW.employee_id AND ev.outcome='CHECK_OUT')
    THEN RAISE(ABORT,'check-out evidence does not match employee or direction') END;
END;
CREATE TRIGGER payroll_item_source_insert BEFORE INSERT ON payroll_items
BEGIN
  SELECT CASE WHEN NEW.source_record_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM attendance_records r JOIN payroll p ON p.payroll_id=NEW.payroll_id
      WHERE r.record_id=NEW.source_record_id AND r.employee_id=p.employee_id AND r.branch_id=p.branch_id)
    THEN RAISE(ABORT,'payroll attendance source belongs to another employee or branch') END;
  SELECT CASE WHEN NEW.source_allowance_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM weekly_allowances w JOIN payroll p ON p.payroll_id=NEW.payroll_id
      WHERE w.allowance_id=NEW.source_allowance_id AND w.employee_id=p.employee_id)
    THEN RAISE(ABORT,'payroll weekly allowance source belongs to another employee') END;
END;

CREATE TRIGGER attendance_event_link_update BEFORE UPDATE ON attendance_records
BEGIN
  SELECT CASE WHEN NEW.check_in_event_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM attendance_events ev JOIN card_assignments a ON a.assignment_id=ev.assignment_id
      WHERE ev.event_id=NEW.check_in_event_id AND a.employee_id=NEW.employee_id AND ev.outcome='CHECK_IN')
    THEN RAISE(ABORT,'check-in evidence does not match employee or direction') END;
  SELECT CASE WHEN NEW.check_out_event_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM attendance_events ev JOIN card_assignments a ON a.assignment_id=ev.assignment_id
      WHERE ev.event_id=NEW.check_out_event_id AND a.employee_id=NEW.employee_id AND ev.outcome='CHECK_OUT')
    THEN RAISE(ABORT,'check-out evidence does not match employee or direction') END;
END;
CREATE TRIGGER payroll_item_source_update BEFORE UPDATE ON payroll_items
BEGIN
  SELECT CASE WHEN NEW.source_record_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM attendance_records r JOIN payroll p ON p.payroll_id=NEW.payroll_id
      WHERE r.record_id=NEW.source_record_id AND r.employee_id=p.employee_id AND r.branch_id=p.branch_id)
    THEN RAISE(ABORT,'payroll attendance source belongs to another employee or branch') END;
  SELECT CASE WHEN NEW.source_allowance_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM weekly_allowances w JOIN payroll p ON p.payroll_id=NEW.payroll_id
      WHERE w.allowance_id=NEW.source_allowance_id AND w.employee_id=p.employee_id)
    THEN RAISE(ABORT,'payroll weekly allowance source belongs to another employee') END;
END;

-- Net time is derived; no duplicate stored duration that could become stale.
CREATE VIEW v_attendance_summary AS
SELECT r.record_id, r.branch_id, r.employee_id, e.employee_code, e.name AS employee_name,
 r.work_date, r.check_in_at, r.check_out_at, r.status, r.confirmed_at,
 CASE WHEN r.check_out_at IS NULL THEN NULL ELSE r.check_out_at-r.check_in_at END AS gross_seconds,
 coalesce(b.break_seconds,0) AS break_seconds,
 CASE WHEN r.check_out_at IS NULL THEN NULL ELSE r.check_out_at-r.check_in_at-coalesce(b.break_seconds,0) END AS worked_seconds,
 coalesce(b.untimed_breaks,0) AS untimed_breaks,
 r.revision
FROM attendance_records r JOIN employees e ON e.employee_id=r.employee_id
LEFT JOIN (SELECT record_id, sum(duration_seconds) AS break_seconds,
 sum(CASE WHEN start_at IS NULL THEN 1 ELSE 0 END) AS untimed_breaks FROM break_records GROUP BY record_id) b
 ON b.record_id=r.record_id;

CREATE VIEW v_card_registry AS
SELECT c.card_id,c.branch_id,c.uid,c.card_number,c.status AS card_status,
 a.assignment_id,e.employee_id,e.name,e.phone,e.status AS employee_status,
 CASE WHEN c.status<>'ENABLED' THEN c.status
      WHEN a.assignment_id IS NULL THEN 'AVAILABLE'
      WHEN e.status<>'ACTIVE' THEN 'EMPLOYEE_INACTIVE'
      ELSE 'ASSIGNED' END AS display_status
FROM rfid_cards c LEFT JOIN card_assignments a ON a.card_id=c.card_id AND a.returned_at IS NULL
LEFT JOIN employees e ON e.employee_id=a.employee_id;

CREATE VIEW v_latest_final_payroll AS
SELECT p.* FROM payroll p WHERE p.status='FINAL'
AND NOT EXISTS(SELECT 1 FROM payroll q WHERE q.employee_id=p.employee_id
 AND q.period_start=p.period_start AND q.period_end=p.period_end
 AND q.status='FINAL' AND q.revision>p.revision);

INSERT INTO app_settings(setting_key,value_json,note) VALUES
 ('duplicate_window_seconds','3','Per UID, initial default'),
 ('review_session_max_seconds','57600','16-hour anomaly threshold, not a legal limit'),
 ('backup_retention_days','30','Backup rotation only; not legal data retention'),
 ('timezone','"Asia/Seoul"','Local display and work date'),
 ('sync_enabled','false','Project B not connected');


-- Administrator role extension (fresh EMPTY DB).
ALTER TABLE admin_users ADD COLUMN role TEXT NOT NULL DEFAULT 'ADMIN' CHECK(role IN ('SUPER_ADMIN','ADMIN'));

ALTER TABLE admin_users ADD COLUMN deleted_at INTEGER CHECK(deleted_at IS NULL OR deleted_at>=0);

ALTER TABLE admin_users ADD COLUMN deleted_by TEXT REFERENCES admin_users(admin_id);

CREATE UNIQUE INDEX ux_single_super_admin ON admin_users(role)
       WHERE role='SUPER_ADMIN';

CREATE TRIGGER tr_admin_role_insert BEFORE INSERT ON admin_users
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
       END;

CREATE TRIGGER tr_admin_role_update BEFORE UPDATE ON admin_users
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
       END;

CREATE TRIGGER tr_admin_no_delete BEFORE DELETE ON admin_users
       BEGIN
         SELECT RAISE(ABORT,'Physical administrator deletion is prohibited');
       END;

-- Employee extension (fresh EMPTY DB).
ALTER TABLE employees ADD COLUMN position TEXT
       CHECK(position IS NULL OR (length(trim(position)) BETWEEN 1 AND 80));

ALTER TABLE employees ADD COLUMN revision INTEGER NOT NULL DEFAULT 1
       CHECK(revision >= 1);

CREATE UNIQUE INDEX ux_employee_branch_code_nocase
       ON employees(branch_id, employee_code COLLATE NOCASE);

CREATE INDEX ix_employee_branch_status_name
       ON employees(branch_id, status, name, employee_id);

CREATE TRIGGER tr_employee_v3_validate_insert BEFORE INSERT ON employees
        WHEN (
    length(trim(NEW.employee_code)) NOT BETWEEN 1 AND 64
    OR NEW.employee_code <> trim(NEW.employee_code)
    OR length(trim(NEW.name)) NOT BETWEEN 1 AND 100
    OR length(NEW.hired_on) <> 10 OR NEW.hired_on < '0001-01-01'
    OR date(NEW.hired_on, '+0 days') IS NOT NEW.hired_on
    OR (NEW.resigned_on IS NOT NULL AND (
        length(NEW.resigned_on) <> 10 OR NEW.resigned_on < '0001-01-01'
        OR date(NEW.resigned_on, '+0 days') IS NOT NEW.resigned_on
        OR NEW.resigned_on < NEW.hired_on))
) OR NEW.revision <> 1
        OR EXISTS(SELECT 1 FROM employees WHERE employee_id=NEW.employee_id
           OR (branch_id=NEW.branch_id AND employee_code=NEW.employee_code COLLATE NOCASE))
        BEGIN SELECT RAISE(ABORT,'Invalid employee data'); END;

CREATE TRIGGER tr_employee_v3_validate_update BEFORE UPDATE ON employees
        WHEN (
    length(trim(NEW.employee_code)) NOT BETWEEN 1 AND 64
    OR NEW.employee_code <> trim(NEW.employee_code)
    OR length(trim(NEW.name)) NOT BETWEEN 1 AND 100
    OR length(NEW.hired_on) <> 10 OR NEW.hired_on < '0001-01-01'
    OR date(NEW.hired_on, '+0 days') IS NOT NEW.hired_on
    OR (NEW.resigned_on IS NOT NULL AND (
        length(NEW.resigned_on) <> 10 OR NEW.resigned_on < '0001-01-01'
        OR date(NEW.resigned_on, '+0 days') IS NOT NEW.resigned_on
        OR NEW.resigned_on < NEW.hired_on))
)
        BEGIN SELECT RAISE(ABORT,'Invalid employee data'); END;

CREATE TRIGGER tr_employee_v3_identity_revision BEFORE UPDATE ON employees
       WHEN NEW.employee_id IS NOT OLD.employee_id OR NEW.branch_id IS NOT OLD.branch_id
         OR NEW.created_at IS NOT OLD.created_at OR NEW.revision <> OLD.revision + 1
       BEGIN SELECT RAISE(ABORT,'Employee identity is immutable; increment revision'); END;

ALTER TABLE employees ADD COLUMN workplace_code TEXT
       CHECK(workplace_code IS NULL OR workplace_code IN ('SS_GN1','SS_GN2','BT_GN1','BT_GN2'));
ALTER TABLE employees ADD COLUMN deleted_at INTEGER CHECK(deleted_at IS NULL OR deleted_at > 0);
ALTER TABLE employees ADD COLUMN deleted_by TEXT REFERENCES admin_users(admin_id);
CREATE INDEX ix_employee_visible ON employees(branch_id,deleted_at,employee_code);
CREATE TRIGGER tr_employee_v4_insert BEFORE INSERT ON employees
       WHEN NEW.deleted_at IS NOT NULL OR NEW.deleted_by IS NOT NULL
       BEGIN SELECT RAISE(ABORT,'New employee cannot be deleted'); END;
CREATE TRIGGER tr_employee_v4_delete_state BEFORE UPDATE ON employees
       WHEN OLD.deleted_at IS NOT NULL OR OLD.deleted_by IS NOT NULL
         OR ((NEW.deleted_at IS NULL) <> (NEW.deleted_by IS NULL))
         OR (NEW.deleted_at IS NOT NULL AND (
              NEW.status='ACTIVE'
              OR NOT EXISTS (SELECT 1 FROM admin_users WHERE admin_id=NEW.deleted_by AND is_active=1 AND deleted_at IS NULL)
              OR EXISTS (SELECT 1 FROM attendance_records WHERE branch_id=OLD.branch_id
                         AND employee_id=OLD.employee_id AND check_out_at IS NULL AND status<>'VOID')
              OR EXISTS (SELECT 1 FROM card_assignments WHERE branch_id=OLD.branch_id
                         AND employee_id=OLD.employee_id AND returned_at IS NULL)))
       BEGIN SELECT RAISE(ABORT,'Invalid employee deletion state'); END;
CREATE TRIGGER tr_employee_v4_no_delete BEFORE DELETE ON employees
       BEGIN SELECT RAISE(ABORT,'Physical employee deletion prohibited'); END;

CREATE TRIGGER tr_employment_conditions_insert BEFORE INSERT ON employment_terms
        WHEN ((NEW.daily_scheduled_seconds IS NULL) <> (NEW.daily_break_seconds IS NULL))
 OR (NEW.daily_scheduled_seconds IS NOT NULL AND
    (NEW.conditions_confirmed<>1 OR NEW.daily_break_seconds>=NEW.daily_scheduled_seconds
     OR NEW.weekly_contract_days IS NULL OR NEW.weekly_contract_seconds IS NULL
     OR NEW.weekly_contract_seconds<>(NEW.daily_scheduled_seconds-NEW.daily_break_seconds)*NEW.weekly_contract_days))
 OR (NEW.conditions_confirmed=1 AND
    (((NEW.weekly_contract_seconds IS NULL) <> (NEW.weekly_contract_days IS NULL))
     OR (NEW.weekly_contract_seconds IS NOT NULL AND NEW.weekly_contract_seconds<=0)))
        BEGIN SELECT RAISE(ABORT,'Invalid employment conditions'); END;

CREATE TRIGGER tr_employment_conditions_update BEFORE UPDATE ON employment_terms
        WHEN ((NEW.daily_scheduled_seconds IS NULL) <> (NEW.daily_break_seconds IS NULL))
 OR (NEW.daily_scheduled_seconds IS NOT NULL AND
    (NEW.conditions_confirmed<>1 OR NEW.daily_break_seconds>=NEW.daily_scheduled_seconds
     OR NEW.weekly_contract_days IS NULL OR NEW.weekly_contract_seconds IS NULL
     OR NEW.weekly_contract_seconds<>(NEW.daily_scheduled_seconds-NEW.daily_break_seconds)*NEW.weekly_contract_days))
 OR (NEW.conditions_confirmed=1 AND
    (((NEW.weekly_contract_seconds IS NULL) <> (NEW.weekly_contract_days IS NULL))
     OR (NEW.weekly_contract_seconds IS NOT NULL AND NEW.weekly_contract_seconds<=0)))
        BEGIN SELECT RAISE(ABORT,'Invalid employment conditions'); END;

ALTER TABLE employment_terms ADD COLUMN work_weekday_mask INTEGER CHECK(work_weekday_mask IS NULL OR work_weekday_mask BETWEEN 1 AND 127);

ALTER TABLE employment_terms ADD COLUMN work_start_minute INTEGER CHECK(work_start_minute IS NULL OR work_start_minute BETWEEN 0 AND 1439);

ALTER TABLE employment_terms ADD COLUMN work_end_minute INTEGER CHECK(work_end_minute IS NULL OR work_end_minute BETWEEN 1 AND 2878);

ALTER TABLE employment_terms ADD COLUMN break_start_minute INTEGER CHECK(break_start_minute IS NULL OR break_start_minute BETWEEN 0 AND 2878);

ALTER TABLE employment_terms ADD COLUMN break_end_minute INTEGER CHECK(break_end_minute IS NULL OR break_end_minute BETWEEN 1 AND 2878);

CREATE TRIGGER tr_contract_schedule_insert BEFORE INSERT ON employment_terms
        WHEN (NEW.work_weekday_mask IS NOT NULL OR NEW.work_start_minute IS NOT NULL OR NEW.work_end_minute IS NOT NULL OR NEW.break_start_minute IS NOT NULL OR NEW.break_end_minute IS NOT NULL) AND (
 NEW.schedule_type <> 'FIXED' OR NEW.conditions_confirmed <> 1
 OR NEW.work_weekday_mask IS NULL OR NEW.work_start_minute IS NULL OR NEW.work_end_minute IS NULL
 OR NEW.work_end_minute <= NEW.work_start_minute OR NEW.work_end_minute >= NEW.work_start_minute + 1440
 OR ((NEW.break_start_minute IS NULL) <> (NEW.break_end_minute IS NULL))
 OR (NEW.break_start_minute IS NOT NULL AND
    (NEW.break_start_minute < NEW.work_start_minute OR NEW.break_end_minute > NEW.work_end_minute
     OR NEW.break_end_minute <= NEW.break_start_minute))
 OR NEW.weekly_contract_days IS NOT (((NEW.work_weekday_mask >> 0) & 1)+((NEW.work_weekday_mask >> 1) & 1)+((NEW.work_weekday_mask >> 2) & 1)+((NEW.work_weekday_mask >> 3) & 1)+((NEW.work_weekday_mask >> 4) & 1)+((NEW.work_weekday_mask >> 5) & 1)+((NEW.work_weekday_mask >> 6) & 1))
 OR NEW.daily_scheduled_seconds IS NOT ((NEW.work_end_minute-NEW.work_start_minute)*60)
 OR NEW.daily_break_seconds IS NOT (coalesce(NEW.break_end_minute-NEW.break_start_minute,0)*60)
 OR NEW.weekly_contract_seconds IS NOT ((NEW.daily_scheduled_seconds-NEW.daily_break_seconds)*NEW.weekly_contract_days)
)
        BEGIN SELECT RAISE(ABORT,'Invalid contract schedule details'); END;

CREATE TRIGGER tr_contract_schedule_update BEFORE UPDATE ON employment_terms
        WHEN (NEW.work_weekday_mask IS NOT NULL OR NEW.work_start_minute IS NOT NULL OR NEW.work_end_minute IS NOT NULL OR NEW.break_start_minute IS NOT NULL OR NEW.break_end_minute IS NOT NULL) AND (
 NEW.schedule_type <> 'FIXED' OR NEW.conditions_confirmed <> 1
 OR NEW.work_weekday_mask IS NULL OR NEW.work_start_minute IS NULL OR NEW.work_end_minute IS NULL
 OR NEW.work_end_minute <= NEW.work_start_minute OR NEW.work_end_minute >= NEW.work_start_minute + 1440
 OR ((NEW.break_start_minute IS NULL) <> (NEW.break_end_minute IS NULL))
 OR (NEW.break_start_minute IS NOT NULL AND
    (NEW.break_start_minute < NEW.work_start_minute OR NEW.break_end_minute > NEW.work_end_minute
     OR NEW.break_end_minute <= NEW.break_start_minute))
 OR NEW.weekly_contract_days IS NOT (((NEW.work_weekday_mask >> 0) & 1)+((NEW.work_weekday_mask >> 1) & 1)+((NEW.work_weekday_mask >> 2) & 1)+((NEW.work_weekday_mask >> 3) & 1)+((NEW.work_weekday_mask >> 4) & 1)+((NEW.work_weekday_mask >> 5) & 1)+((NEW.work_weekday_mask >> 6) & 1))
 OR NEW.daily_scheduled_seconds IS NOT ((NEW.work_end_minute-NEW.work_start_minute)*60)
 OR NEW.daily_break_seconds IS NOT (coalesce(NEW.break_end_minute-NEW.break_start_minute,0)*60)
 OR NEW.weekly_contract_seconds IS NOT ((NEW.daily_scheduled_seconds-NEW.daily_break_seconds)*NEW.weekly_contract_days)
)
        BEGIN SELECT RAISE(ABORT,'Invalid contract schedule details'); END;

CREATE TABLE employment_variable_shifts (
        term_id TEXT NOT NULL REFERENCES employment_terms(term_id) ON DELETE RESTRICT,
        work_date TEXT NOT NULL CHECK(length(work_date)=10 AND work_date BETWEEN '1970-01-01' AND '9998-12-31'
              AND date(work_date,'+0 days') IS NOT NULL AND date(work_date,'+0 days')=work_date),
        work_start_minute INTEGER NOT NULL CHECK(work_start_minute BETWEEN 0 AND 1439),
        work_end_minute INTEGER NOT NULL CHECK(work_end_minute>work_start_minute AND work_end_minute<work_start_minute+1440),
        break_start_minute INTEGER,
        break_end_minute INTEGER,
        PRIMARY KEY(term_id,work_date),
        CHECK((break_start_minute IS NULL AND break_end_minute IS NULL) OR
            (break_start_minute IS NOT NULL AND break_end_minute IS NOT NULL
             AND break_start_minute>=work_start_minute AND break_end_minute<=work_end_minute
             AND break_end_minute>break_start_minute
             AND break_end_minute-break_start_minute<work_end_minute-work_start_minute))
    ) STRICT;

CREATE TRIGGER tr_variable_shift_insert BEFORE INSERT ON employment_variable_shifts
        WHEN NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
                       AND t.schedule_type='VARIABLE' AND t.conditions_confirmed=1
                       AND t.effective_from<=NEW.work_date AND (t.effective_to IS NULL OR NEW.work_date<t.effective_to))
          OR EXISTS(SELECT 1 FROM employment_variable_shifts s
                    JOIN employment_terms old_t ON old_t.term_id=s.term_id
                    JOIN employment_terms new_t ON new_t.term_id=NEW.term_id
                    WHERE old_t.employee_id=new_t.employee_id
                      AND s.work_date BETWEEN date(NEW.work_date,'-1 day') AND date(NEW.work_date,'+1 day')
                      AND julianday(s.work_date)*1440+s.work_start_minute<julianday(NEW.work_date)*1440+NEW.work_end_minute
                      AND julianday(NEW.work_date)*1440+NEW.work_start_minute<julianday(s.work_date)*1440+s.work_end_minute)
        BEGIN SELECT RAISE(ABORT,'Invalid or overlapping variable shift'); END;

CREATE TRIGGER tr_variable_shift_update BEFORE UPDATE ON employment_variable_shifts
        WHEN NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
                       AND t.schedule_type='VARIABLE' AND t.conditions_confirmed=1
                       AND t.effective_from<=NEW.work_date AND (t.effective_to IS NULL OR NEW.work_date<t.effective_to))
          OR EXISTS(SELECT 1 FROM employment_variable_shifts s
                    JOIN employment_terms old_t ON old_t.term_id=s.term_id
                    JOIN employment_terms new_t ON new_t.term_id=NEW.term_id
                    WHERE old_t.employee_id=new_t.employee_id
                      AND s.work_date BETWEEN date(NEW.work_date,'-1 day') AND date(NEW.work_date,'+1 day')
                      AND julianday(s.work_date)*1440+s.work_start_minute<julianday(NEW.work_date)*1440+NEW.work_end_minute
                      AND julianday(NEW.work_date)*1440+NEW.work_start_minute<julianday(s.work_date)*1440+s.work_end_minute AND NOT (s.term_id=OLD.term_id AND s.work_date=OLD.work_date))
        BEGIN SELECT RAISE(ABORT,'Invalid or overlapping variable shift'); END;

CREATE TRIGGER tr_variable_shift_term_update
      BEFORE UPDATE OF schedule_type, conditions_confirmed, effective_from,effective_to ON employment_terms
      WHEN EXISTS(SELECT 1 FROM employment_variable_shifts s WHERE s.term_id=OLD.term_id
                  AND (NEW.schedule_type<>'VARIABLE' OR NEW.conditions_confirmed<>1 OR
                      s.work_date<NEW.effective_from OR (NEW.effective_to IS NOT NULL AND s.work_date>=NEW.effective_to)))
      BEGIN SELECT RAISE(ABORT,'Variable shift outside updated contract'); END;

CREATE UNIQUE INDEX uq_card_canonical_uid ON rfid_cards
       (branch_id, upper(trim(uid,char(32)||char(9)||char(13)||char(10))));

CREATE TRIGGER tr_card_v8_terminal BEFORE UPDATE OF status ON rfid_cards
       WHEN OLD.status IN ('LOST','DAMAGED','DEFECTIVE','RETIRED') AND NEW.status<>OLD.status
       BEGIN SELECT RAISE(ABORT,'invalidated physical cards cannot be reactivated'); END;

CREATE TABLE rfid_card_incidents (
        incident_id TEXT PRIMARY KEY,
        branch_id TEXT NOT NULL,
        card_id TEXT NOT NULL UNIQUE,
        assignment_id TEXT UNIQUE,
        status TEXT NOT NULL CHECK(status IN ('LOST','DAMAGED','DEFECTIVE')),
        reported_at INTEGER NOT NULL CHECK(reported_at>=0),
        reported_by TEXT NOT NULL REFERENCES admin_users(admin_id),
        reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 500),
        replacement_assignment_id TEXT UNIQUE,
        FOREIGN KEY(card_id,branch_id) REFERENCES rfid_cards(card_id,branch_id),
        FOREIGN KEY(assignment_id,branch_id) REFERENCES card_assignments(assignment_id,branch_id),
        FOREIGN KEY(replacement_assignment_id,branch_id) REFERENCES card_assignments(assignment_id,branch_id),
        CHECK(replacement_assignment_id IS NULL OR
              (assignment_id IS NOT NULL AND replacement_assignment_id<>assignment_id))
       ) STRICT;

CREATE TRIGGER tr_card_incident_insert BEFORE INSERT ON rfid_card_incidents
       WHEN NEW.replacement_assignment_id IS NOT NULL OR NOT EXISTS(
         SELECT 1 FROM rfid_cards c WHERE c.card_id=NEW.card_id AND c.branch_id=NEW.branch_id AND c.status=NEW.status)
       OR (NEW.assignment_id IS NOT NULL AND NOT EXISTS(
         SELECT 1 FROM card_assignments a WHERE a.assignment_id=NEW.assignment_id
         AND a.branch_id=NEW.branch_id AND a.card_id=NEW.card_id AND a.returned_at=NEW.reported_at
         AND a.returned_by=NEW.reported_by))
       BEGIN SELECT RAISE(ABORT,'incident source does not match returned card'); END;

CREATE TRIGGER tr_card_incident_replacement BEFORE UPDATE ON rfid_card_incidents
       WHEN OLD.replacement_assignment_id IS NOT NULL OR NEW.replacement_assignment_id IS NULL
       OR NEW.incident_id<>OLD.incident_id OR NEW.branch_id<>OLD.branch_id OR NEW.card_id<>OLD.card_id
       OR NEW.assignment_id IS NOT OLD.assignment_id OR NEW.status<>OLD.status
       OR NEW.reported_at<>OLD.reported_at OR NEW.reported_by<>OLD.reported_by OR NEW.reason<>OLD.reason
       OR NOT EXISTS(SELECT 1 FROM card_assignments new_a JOIN card_assignments old_a
          ON old_a.employee_id=new_a.employee_id AND old_a.branch_id=new_a.branch_id
          WHERE old_a.assignment_id=OLD.assignment_id AND new_a.assignment_id=NEW.replacement_assignment_id
            AND new_a.branch_id=OLD.branch_id AND new_a.card_id<>OLD.card_id
            AND new_a.assigned_at>=OLD.reported_at AND new_a.returned_at IS NULL)
       BEGIN SELECT RAISE(ABORT,'invalid incident replacement'); END;

CREATE TRIGGER tr_card_incident_no_delete BEFORE DELETE ON rfid_card_incidents
       BEGIN SELECT RAISE(ABORT,'incident history is immutable'); END;

-- STEP 22-A schedule storage
CREATE TABLE work_schedule_templates (
        term_id TEXT NOT NULL REFERENCES employment_terms(term_id) ON DELETE RESTRICT,
        weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
        work_start_minute INTEGER NOT NULL CHECK(work_start_minute BETWEEN 0 AND 1439),
        work_end_minute INTEGER NOT NULL CHECK(work_end_minute>work_start_minute
                                               AND work_end_minute<work_start_minute+1440),
        break_start_minute INTEGER,
        break_end_minute INTEGER,
        PRIMARY KEY(term_id,weekday),
        CHECK((break_start_minute IS NULL AND break_end_minute IS NULL) OR
              (break_start_minute IS NOT NULL AND break_end_minute IS NOT NULL
               AND break_start_minute>=work_start_minute AND break_end_minute<=work_end_minute
               AND break_end_minute>break_start_minute
               AND break_end_minute-break_start_minute<work_end_minute-work_start_minute))
    ) STRICT;

ALTER TABLE work_schedules ADD COLUMN term_id TEXT REFERENCES employment_terms(term_id);

ALTER TABLE work_schedules ADD COLUMN source TEXT NOT NULL DEFAULT 'LEGACY'
         CHECK(source IN ('LEGACY','GENERATED','MANUAL'));

ALTER TABLE work_schedules ADD COLUMN break_start_at INTEGER;

ALTER TABLE work_schedules ADD COLUMN break_end_at INTEGER;

ALTER TABLE work_schedules ADD COLUMN revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1);

CREATE UNIQUE INDEX uq_work_schedule_active_interval ON work_schedules(employee_id,start_at,end_at) WHERE status='PLANNED';

CREATE INDEX ix_work_schedule_term_date ON work_schedules(term_id,work_date);

CREATE INDEX ix_event_reviews_record ON attendance_event_reviews(record_id);

CREATE TABLE work_schedule_substitutions (
        substitution_id TEXT PRIMARY KEY,
        original_schedule_id TEXT NOT NULL REFERENCES work_schedules(schedule_id),
        replacement_schedule_id TEXT NOT NULL REFERENCES work_schedules(schedule_id),
        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','CANCELLED')),
        reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 500),
        created_at INTEGER NOT NULL DEFAULT (unixepoch()),
        created_by TEXT NOT NULL REFERENCES admin_users(admin_id),
        cancelled_at INTEGER,
        cancelled_by TEXT REFERENCES admin_users(admin_id),
        CHECK(original_schedule_id<>replacement_schedule_id),
        CHECK((status='ACTIVE' AND cancelled_at IS NULL AND cancelled_by IS NULL) OR
              (status='CANCELLED' AND cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL
               AND cancelled_at>=created_at))
    ) STRICT;

CREATE UNIQUE INDEX uq_work_substitution_active_replacement ON work_schedule_substitutions(replacement_schedule_id) WHERE status='ACTIVE';

CREATE INDEX ix_work_substitution_original ON work_schedule_substitutions(original_schedule_id,status);

CREATE TRIGGER tr_weekday_template_insert BEFORE INSERT ON work_schedule_templates
        WHEN NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
         AND t.schedule_type='FIXED' AND t.conditions_confirmed=1
         AND t.work_weekday_mask IS NULL AND t.daily_scheduled_seconds IS NULL
         AND t.weekly_contract_days IS NOT NULL AND t.weekly_contract_seconds>0)
        OR EXISTS(SELECT 1 FROM work_schedule_templates s WHERE s.term_id=NEW.term_id
                  AND ((s.weekday*1440+s.work_start_minute+(-10080)<NEW.weekday*1440+NEW.work_end_minute AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+(-10080)) OR (s.weekday*1440+s.work_start_minute+(0)<NEW.weekday*1440+NEW.work_end_minute AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+(0)) OR (s.weekday*1440+s.work_start_minute+(10080)<NEW.weekday*1440+NEW.work_end_minute AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+(10080))))
        BEGIN SELECT RAISE(ABORT,'Invalid or overlapping weekday template'); END;

CREATE TRIGGER tr_weekday_template_update BEFORE UPDATE ON work_schedule_templates
        WHEN NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
         AND t.schedule_type='FIXED' AND t.conditions_confirmed=1
         AND t.work_weekday_mask IS NULL AND t.daily_scheduled_seconds IS NULL
         AND t.weekly_contract_days IS NOT NULL AND t.weekly_contract_seconds>0)
        OR EXISTS(SELECT 1 FROM work_schedule_templates s WHERE s.term_id=NEW.term_id AND NOT (s.term_id=OLD.term_id AND s.weekday=OLD.weekday)
                  AND ((s.weekday*1440+s.work_start_minute+(-10080)<NEW.weekday*1440+NEW.work_end_minute AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+(-10080)) OR (s.weekday*1440+s.work_start_minute+(0)<NEW.weekday*1440+NEW.work_end_minute AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+(0)) OR (s.weekday*1440+s.work_start_minute+(10080)<NEW.weekday*1440+NEW.work_end_minute AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+(10080))))
        BEGIN SELECT RAISE(ABORT,'Invalid or overlapping weekday template'); END;

CREATE TRIGGER tr_weekday_template_term_update BEFORE UPDATE ON employment_terms
       WHEN EXISTS(SELECT 1 FROM work_schedule_templates s WHERE s.term_id=OLD.term_id)
       AND (NEW.term_id<>OLD.term_id OR NEW.employee_id<>OLD.employee_id OR NEW.schedule_type<>'FIXED'
       OR NEW.conditions_confirmed<>1 OR NEW.work_weekday_mask IS NOT NULL
       OR NEW.daily_scheduled_seconds IS NOT NULL OR NEW.weekly_contract_days IS NOT OLD.weekly_contract_days
       OR NEW.weekly_contract_seconds IS NOT OLD.weekly_contract_seconds)
       BEGIN SELECT RAISE(ABORT,'Remove/revalidate templates before changing contract'); END;

CREATE TRIGGER tr_work_schedule_insert BEFORE INSERT ON work_schedules
       WHEN (NEW.work_date NOT BETWEEN '1970-01-01' AND '9998-12-31'
       OR date(NEW.work_date,'+0 days') IS NOT NEW.work_date
       OR NEW.start_at<0 OR date(NEW.start_at,'unixepoch','+9 hours') IS NOT NEW.work_date
       OR NEW.end_at-NEW.start_at>86400
       OR NEW.planned_break_seconds>=NEW.end_at-NEW.start_at
       OR ((NEW.break_start_at IS NULL)<>(NEW.break_end_at IS NULL))
       OR (NEW.break_start_at IS NOT NULL AND (NEW.break_start_at<NEW.start_at
            OR NEW.break_end_at>NEW.end_at OR NEW.break_end_at<=NEW.break_start_at
            OR NEW.break_end_at-NEW.break_start_at<>NEW.planned_break_seconds))
       OR (NEW.source='GENERATED' AND (NEW.term_id IS NULL OR NEW.schedule_kind<>'CONTRACTED'))
       OR (NEW.term_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
            AND t.employee_id=NEW.employee_id
            AND (NEW.status='CANCELLED' OR (t.effective_from<=NEW.work_date
                 AND (t.effective_to IS NULL OR NEW.work_date<t.effective_to)))))
       OR (NEW.status='PLANNED' AND NOT EXISTS(SELECT 1 FROM employees e WHERE e.employee_id=NEW.employee_id
            AND e.deleted_at IS NULL AND e.hired_on<=NEW.work_date
            AND (e.resigned_on IS NULL OR NEW.work_date<=e.resigned_on)))) OR (NEW.status='PLANNED' AND EXISTS(SELECT 1 FROM work_schedules s
              WHERE s.employee_id=NEW.employee_id AND s.status='PLANNED'
                AND s.start_at<NEW.end_at AND NEW.start_at<s.end_at))
       BEGIN SELECT RAISE(ABORT,'Invalid or overlapping work schedule'); END;

CREATE TRIGGER tr_work_schedule_update BEFORE UPDATE ON work_schedules
       WHEN (NEW.status='PLANNED' AND (NEW.work_date NOT BETWEEN '1970-01-01' AND '9998-12-31'
       OR date(NEW.work_date,'+0 days') IS NOT NEW.work_date
       OR NEW.start_at<0 OR date(NEW.start_at,'unixepoch','+9 hours') IS NOT NEW.work_date
       OR NEW.end_at-NEW.start_at>86400
       OR NEW.planned_break_seconds>=NEW.end_at-NEW.start_at
       OR ((NEW.break_start_at IS NULL)<>(NEW.break_end_at IS NULL))
       OR (NEW.break_start_at IS NOT NULL AND (NEW.break_start_at<NEW.start_at
            OR NEW.break_end_at>NEW.end_at OR NEW.break_end_at<=NEW.break_start_at
            OR NEW.break_end_at-NEW.break_start_at<>NEW.planned_break_seconds))
       OR (NEW.source='GENERATED' AND (NEW.term_id IS NULL OR NEW.schedule_kind<>'CONTRACTED'))
       OR (NEW.term_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
            AND t.employee_id=NEW.employee_id
            AND (NEW.status='CANCELLED' OR (t.effective_from<=NEW.work_date
                 AND (t.effective_to IS NULL OR NEW.work_date<t.effective_to)))))
       OR (NEW.status='PLANNED' AND NOT EXISTS(SELECT 1 FROM employees e WHERE e.employee_id=NEW.employee_id
            AND e.deleted_at IS NULL AND e.hired_on<=NEW.work_date
            AND (e.resigned_on IS NULL OR NEW.work_date<=e.resigned_on))))) OR (NEW.status='PLANNED' AND EXISTS(SELECT 1 FROM work_schedules s
              WHERE s.employee_id=NEW.employee_id AND s.status='PLANNED' AND s.schedule_id<>OLD.schedule_id
                AND s.start_at<NEW.end_at AND NEW.start_at<s.end_at))
       BEGIN SELECT RAISE(ABORT,'Invalid or overlapping work schedule'); END;

CREATE TRIGGER tr_work_schedule_identity BEFORE UPDATE ON work_schedules
       WHEN NEW.schedule_id<>OLD.schedule_id OR NEW.employee_id<>OLD.employee_id OR NEW.created_at<>OLD.created_at
         OR OLD.status='CANCELLED' OR NEW.revision<>OLD.revision+1
         OR (NEW.status='CANCELLED' AND (NEW.work_date<>OLD.work_date OR NEW.start_at<>OLD.start_at
              OR NEW.end_at<>OLD.end_at OR NEW.term_id IS NOT OLD.term_id OR NEW.source<>OLD.source
              OR NEW.planned_break_seconds<>OLD.planned_break_seconds OR NEW.contracted_seconds<>OLD.contracted_seconds
              OR NEW.schedule_kind<>OLD.schedule_kind OR NEW.break_start_at IS NOT OLD.break_start_at
              OR NEW.break_end_at IS NOT OLD.break_end_at OR NEW.note IS NOT OLD.note))
       BEGIN SELECT RAISE(ABORT,'Invalid or immutable work schedule'); END;

CREATE TRIGGER tr_work_schedule_no_delete BEFORE DELETE ON work_schedules
       BEGIN SELECT RAISE(ABORT,'Cancel work schedule instead'); END;

CREATE TRIGGER tr_work_schedule_term_update BEFORE UPDATE OF employee_id,effective_from,effective_to ON employment_terms
       WHEN EXISTS(SELECT 1 FROM work_schedules s WHERE s.term_id=OLD.term_id AND s.status='PLANNED'
         AND (s.employee_id<>NEW.employee_id OR s.work_date<NEW.effective_from
           OR (NEW.effective_to IS NOT NULL AND s.work_date>=NEW.effective_to)))
       BEGIN SELECT RAISE(ABORT,'Planned schedule outside updated contract'); END;

CREATE TRIGGER tr_work_substitution_insert BEFORE INSERT ON work_schedule_substitutions
       WHEN NEW.status<>'ACTIVE' OR NOT EXISTS(
          SELECT 1 FROM work_schedules o JOIN work_schedules r ON r.schedule_id=NEW.replacement_schedule_id
             JOIN employees oe ON oe.employee_id=o.employee_id JOIN employees re ON re.employee_id=r.employee_id
          WHERE o.schedule_id=NEW.original_schedule_id AND o.employee_id<>r.employee_id
             AND oe.branch_id=re.branch_id AND o.schedule_kind='CONTRACTED' AND r.schedule_kind='EXTRA'
             AND r.status='PLANNED' AND r.start_at>=o.start_at AND r.end_at<=o.end_at)
          OR EXISTS(SELECT 1 FROM work_schedule_substitutions l
             JOIN work_schedules x ON x.schedule_id=l.replacement_schedule_id
             JOIN work_schedules r ON r.schedule_id=NEW.replacement_schedule_id
             WHERE l.original_schedule_id=NEW.original_schedule_id AND l.status='ACTIVE'
               AND x.start_at<r.end_at AND r.start_at<x.end_at)
       BEGIN SELECT RAISE(ABORT,'Invalid or overlapping substitute link'); END;

CREATE TRIGGER tr_work_substitution_update BEFORE UPDATE ON work_schedule_substitutions
       WHEN OLD.status<>'ACTIVE' OR NEW.status<>'CANCELLED'
          OR NEW.substitution_id<>OLD.substitution_id OR NEW.original_schedule_id<>OLD.original_schedule_id
          OR NEW.replacement_schedule_id<>OLD.replacement_schedule_id OR NEW.reason<>OLD.reason
          OR NEW.created_at<>OLD.created_at OR NEW.created_by<>OLD.created_by
       BEGIN SELECT RAISE(ABORT,'Invalid substitute history change'); END;

CREATE TRIGGER tr_work_substitution_no_delete BEFORE DELETE ON work_schedule_substitutions
       BEGIN SELECT RAISE(ABORT,'Cancel substitute link instead'); END;

CREATE TRIGGER tr_work_schedule_linked_guard BEFORE UPDATE ON work_schedules
       WHEN EXISTS(SELECT 1 FROM work_schedule_substitutions l WHERE l.status='ACTIVE'
               AND (l.original_schedule_id=OLD.schedule_id OR l.replacement_schedule_id=OLD.schedule_id))
         AND (NEW.status<>OLD.status OR NEW.work_date<>OLD.work_date OR NEW.start_at<>OLD.start_at
             OR NEW.end_at<>OLD.end_at OR NEW.schedule_kind<>OLD.schedule_kind
             OR NEW.term_id IS NOT OLD.term_id OR NEW.source<>OLD.source
             OR NEW.planned_break_seconds<>OLD.planned_break_seconds OR NEW.contracted_seconds<>OLD.contracted_seconds
             OR NEW.break_start_at IS NOT OLD.break_start_at OR NEW.break_end_at IS NOT OLD.break_end_at)
       BEGIN SELECT RAISE(ABORT,'Active substitute link protects schedule'); END;

ALTER TABLE work_schedule_substitutions ADD COLUMN workplace_code TEXT;
ALTER TABLE work_schedule_substitutions ADD COLUMN reason_code TEXT;
ALTER TABLE work_schedule_substitutions ADD COLUMN previous_substitution_id TEXT REFERENCES work_schedule_substitutions(substitution_id);
ALTER TABLE work_schedule_substitutions ADD COLUMN cancel_reason TEXT;
CREATE UNIQUE INDEX uq_substitution_successor ON work_schedule_substitutions(previous_substitution_id)
       WHERE previous_substitution_id IS NOT NULL;
CREATE TRIGGER tr_substitution_metadata BEFORE INSERT ON work_schedule_substitutions
       WHEN COALESCE(NEW.workplace_code,'') NOT IN ('SS_GN1','SS_GN2','BT_GN1','BT_GN2')
         OR COALESCE(NEW.reason_code,'') NOT IN ('PERSONAL','ILLNESS','LEAVE','SHORTAGE','OTHER')
         OR NEW.cancel_reason IS NOT NULL
         OR EXISTS (SELECT 1 FROM work_schedule_substitutions
                    WHERE replacement_schedule_id=NEW.replacement_schedule_id OR substitution_id=NEW.substitution_id)
         OR NOT EXISTS (SELECT 1 FROM work_schedules WHERE schedule_id=NEW.original_schedule_id AND status='PLANNED')
         OR (NEW.previous_substitution_id IS NOT NULL AND NOT EXISTS (
             SELECT 1 FROM work_schedule_substitutions p WHERE p.substitution_id=NEW.previous_substitution_id
               AND p.original_schedule_id=NEW.original_schedule_id AND p.status='CANCELLED'
               AND p.cancelled_at<=NEW.created_at))
       BEGIN SELECT RAISE(ABORT,'Invalid substitution metadata or predecessor'); END;
CREATE TRIGGER tr_substitution_cancel BEFORE UPDATE ON work_schedule_substitutions
       WHEN NEW.workplace_code IS NOT OLD.workplace_code OR NEW.reason_code IS NOT OLD.reason_code
         OR NEW.previous_substitution_id IS NOT OLD.previous_substitution_id
         OR length(trim(coalesce(NEW.cancel_reason,''))) NOT BETWEEN 1 AND 300
       BEGIN SELECT RAISE(ABORT,'Invalid substitution cancellation'); END;
CREATE TRIGGER tr_substitution_history_guard BEFORE UPDATE ON work_schedules
       WHEN OLD.status='CANCELLED' AND EXISTS (
           SELECT 1 FROM work_schedule_substitutions WHERE replacement_schedule_id=OLD.schedule_id)
       BEGIN SELECT RAISE(ABORT,'Immutable cancelled replacement'); END;
ALTER TABLE attendance_records ADD COLUMN missing_checkout INTEGER NOT NULL DEFAULT 0 CHECK(missing_checkout IN (0,1) AND (missing_checkout=0 OR (status='REVIEW' AND check_out_at IS NULL)));
ALTER TABLE attendance_records ADD COLUMN no_break_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(no_break_confirmed IN (0,1) AND (no_break_confirmed=0 OR check_out_at IS NOT NULL));
ALTER TABLE attendance_records ADD COLUMN entry_source TEXT NOT NULL DEFAULT 'LEGACY' CHECK(entry_source IN ('LEGACY','RFID','MANUAL'));
ALTER TABLE work_day_status ADD COLUMN late_seconds INTEGER CHECK(late_seconds>=0);
ALTER TABLE work_day_status ADD COLUMN early_leave_seconds INTEGER CHECK(early_leave_seconds>=0);
ALTER TABLE work_day_status ADD COLUMN leave_type TEXT;
ALTER TABLE work_day_status ADD COLUMN confirmed_at INTEGER;
ALTER TABLE work_day_status ADD COLUMN confirmed_by TEXT REFERENCES admin_users(admin_id) CHECK((confirmed_at IS NULL)=(confirmed_by IS NULL) AND (confirmed_at IS NULL OR attendance_status NOT IN ('PENDING','REVIEW')));
ALTER TABLE work_day_status ADD COLUMN revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0);
DROP INDEX uq_employee_open_session;
DROP TRIGGER attendance_no_overlap_insert;
DROP TRIGGER attendance_no_overlap_update;
CREATE UNIQUE INDEX uq_employee_open_session ON attendance_records(employee_id)
       WHERE check_out_at IS NULL AND status<>'VOID' AND missing_checkout=0;
CREATE TABLE attendance_corrections(
       correction_id TEXT PRIMARY KEY,record_id TEXT NOT NULL REFERENCES attendance_records(record_id),
       revision INTEGER NOT NULL CHECK(revision>0), action TEXT NOT NULL,
       before_json TEXT CHECK(json_valid(before_json) OR before_json IS NULL),
       after_json TEXT NOT NULL CHECK(json_valid(after_json)),
       reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 500),
       admin_id TEXT NOT NULL REFERENCES admin_users(admin_id),created_at INTEGER NOT NULL DEFAULT(unixepoch()),
       UNIQUE(record_id,revision)) STRICT;
CREATE TABLE employee_leaves(
       leave_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
       start_date TEXT NOT NULL,end_date TEXT NOT NULL CHECK(end_date>=start_date),
       leave_type TEXT NOT NULL CHECK(length(trim(leave_type))>0),
       status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','CANCELLED')),
       counts_as_attended INTEGER CHECK(counts_as_attended IN (0,1)),
       reason TEXT,created_by TEXT NOT NULL REFERENCES admin_users(admin_id),created_at INTEGER NOT NULL DEFAULT(unixepoch()),
       revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
       CHECK(date(start_date,'+0 days') IS start_date AND date(end_date,'+0 days') IS end_date)) STRICT;
CREATE INDEX ix_leave_period ON employee_leaves(employee_id,start_date,end_date);
CREATE TABLE attendance_allocations(
       allocation_id TEXT PRIMARY KEY, record_id TEXT NOT NULL REFERENCES attendance_records(record_id),
       schedule_id TEXT NOT NULL REFERENCES work_schedules(schedule_id),
       kind TEXT NOT NULL CHECK(kind IN ('NORMAL','EXTRA','SUBSTITUTE')),
       start_at INTEGER NOT NULL,end_at INTEGER NOT NULL CHECK(end_at>start_at),
       break_seconds INTEGER NOT NULL DEFAULT 0 CHECK(break_seconds BETWEEN 0 AND end_at-start_at),
       created_by TEXT NOT NULL REFERENCES admin_users(admin_id),created_at INTEGER NOT NULL DEFAULT(unixepoch()),
       UNIQUE(record_id,start_at)) STRICT;
CREATE INDEX ix_allocation_schedule ON attendance_allocations(schedule_id);
CREATE TABLE weekly_attendance_confirmations(
       confirmation_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
       week_start TEXT NOT NULL,week_end TEXT NOT NULL,
       confirmed_at INTEGER NOT NULL,confirmed_by TEXT NOT NULL REFERENCES admin_users(admin_id),
       revoked_at INTEGER,revoked_by TEXT REFERENCES admin_users(admin_id),reason TEXT,
       CHECK(date(week_start,'+0 days') IS week_start AND date(week_start,'+7 days') IS week_end),
       CHECK((revoked_at IS NULL)=(revoked_by IS NULL) AND (revoked_at IS NULL OR length(trim(coalesce(reason,'')))>0))) STRICT;
CREATE UNIQUE INDEX uq_week_current ON weekly_attendance_confirmations(employee_id,week_start)
       WHERE revoked_at IS NULL;
CREATE TABLE attendance_alerts(
       alert_id TEXT PRIMARY KEY,employee_id TEXT NOT NULL REFERENCES employees(employee_id),
       schedule_id TEXT REFERENCES work_schedules(schedule_id),record_id TEXT REFERENCES attendance_records(record_id),
       event_type TEXT NOT NULL,segment_start INTEGER NOT NULL,detected_at INTEGER NOT NULL,
       status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','RESOLVED','CANCELLED')),
       resolved_at INTEGER,revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
       CHECK((status='ACTIVE')=(resolved_at IS NULL)), CHECK(schedule_id IS NOT NULL OR record_id IS NOT NULL)) STRICT;
CREATE UNIQUE INDEX uq_attendance_alert_live ON attendance_alerts(employee_id,event_type,
       coalesce(schedule_id,''),segment_start) WHERE status='ACTIVE';
CREATE VIEW v_attendance_locks AS
       SELECT employee_id,work_date AS first_day,work_date AS last_day,'DAY' AS kind
       FROM work_day_status WHERE confirmed_at IS NOT NULL
       UNION ALL SELECT employee_id,week_start,date(week_end,'-1 day'),'WEEK'
       FROM weekly_attendance_confirmations WHERE revoked_at IS NULL
       UNION ALL SELECT employee_id,period_start,date(period_end,'-1 day'),'PAYROLL'
       FROM payroll WHERE status='FINAL';
CREATE TRIGGER attendance_no_overlap_insert BEFORE INSERT ON attendance_records
        WHEN NEW.status<>'VOID' AND EXISTS(SELECT 1 FROM attendance_records r
          WHERE r.employee_id=NEW.employee_id AND r.status<>'VOID' 
          AND NEW.check_in_at<CASE WHEN r.missing_checkout=1 THEN r.check_in_at+1 ELSE coalesce(r.check_out_at,9223372036854775807) END AND r.check_in_at<CASE WHEN NEW.missing_checkout=1 THEN NEW.check_in_at+1 ELSE coalesce(NEW.check_out_at,9223372036854775807) END) BEGIN SELECT RAISE(ABORT,'employee attendance sessions overlap'); END;
CREATE TRIGGER tr_v11_break_INSERT BEFORE INSERT ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_records WHERE record_id=NEW.record_id AND no_break_confirmed=1) BEGIN SELECT RAISE(ABORT,'clear no-break confirmation first'); END;
CREATE TRIGGER tr_v11_allocation_INSERT BEFORE INSERT ON attendance_allocations
        WHEN 
          NOT EXISTS(SELECT 1 FROM attendance_records r JOIN work_schedules s ON s.employee_id=r.employee_id
            WHERE r.record_id=NEW.record_id AND s.schedule_id=NEW.schedule_id AND s.status='PLANNED'
            AND r.status='COMPLETED' AND NEW.start_at>=r.check_in_at AND NEW.end_at<=r.check_out_at)
          OR EXISTS(SELECT 1 FROM attendance_allocations a WHERE a.record_id=NEW.record_id 
             AND a.start_at<NEW.end_at AND a.end_at>NEW.start_at) BEGIN SELECT RAISE(ABORT,'invalid allocation'); END;
CREATE TRIGGER attendance_no_overlap_update BEFORE UPDATE ON attendance_records
        WHEN NEW.status<>'VOID' AND EXISTS(SELECT 1 FROM attendance_records r
          WHERE r.employee_id=NEW.employee_id AND r.status<>'VOID' AND r.record_id<>OLD.record_id
          AND NEW.check_in_at<CASE WHEN r.missing_checkout=1 THEN r.check_in_at+1 ELSE coalesce(r.check_out_at,9223372036854775807) END AND r.check_in_at<CASE WHEN NEW.missing_checkout=1 THEN NEW.check_in_at+1 ELSE coalesce(NEW.check_out_at,9223372036854775807) END) BEGIN SELECT RAISE(ABORT,'employee attendance sessions overlap'); END;
CREATE TRIGGER tr_v11_break_UPDATE BEFORE UPDATE ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_records WHERE record_id=NEW.record_id AND no_break_confirmed=1) BEGIN SELECT RAISE(ABORT,'clear no-break confirmation first'); END;
CREATE TRIGGER tr_v11_allocation_UPDATE BEFORE UPDATE ON attendance_allocations
        WHEN 
          NOT EXISTS(SELECT 1 FROM attendance_records r JOIN work_schedules s ON s.employee_id=r.employee_id
            WHERE r.record_id=NEW.record_id AND s.schedule_id=NEW.schedule_id AND s.status='PLANNED'
            AND r.status='COMPLETED' AND NEW.start_at>=r.check_in_at AND NEW.end_at<=r.check_out_at)
          OR EXISTS(SELECT 1 FROM attendance_allocations a WHERE a.record_id=NEW.record_id AND a.allocation_id<>OLD.allocation_id
             AND a.start_at<NEW.end_at AND a.end_at>NEW.start_at) BEGIN SELECT RAISE(ABORT,'invalid allocation'); END;
CREATE TRIGGER tr_v11_history_UPDATE BEFORE UPDATE ON attendance_corrections
        WHEN 1 BEGIN SELECT RAISE(ABORT,'immutable correction'); END;
CREATE TRIGGER tr_v11_history_DELETE BEFORE DELETE ON attendance_corrections
        WHEN 1 BEGIN SELECT RAISE(ABORT,'immutable correction'); END;
CREATE TRIGGER tr_v11_evidence BEFORE UPDATE ON attendance_records
        WHEN OLD.record_id<>NEW.record_id
      OR OLD.entry_source<>NEW.entry_source OR OLD.check_in_event_id IS NOT NEW.check_in_event_id
      OR (OLD.check_out_event_id IS NOT NULL AND OLD.check_out_event_id IS NOT NEW.check_out_event_id)
      OR (NEW.no_break_confirmed=1 AND EXISTS(SELECT 1 FROM break_records WHERE record_id=OLD.record_id))
      OR (OLD.confirmed_at IS NOT NULL AND (OLD.no_break_confirmed<>NEW.no_break_confirmed
        OR OLD.missing_checkout<>NEW.missing_checkout)) BEGIN SELECT RAISE(ABORT,'immutable evidence or inconsistent break'); END;
CREATE TRIGGER tr_v11_week_overlap BEFORE INSERT ON weekly_attendance_confirmations
        WHEN EXISTS(
      SELECT 1 FROM weekly_attendance_confirmations WHERE employee_id=NEW.employee_id
      AND revoked_at IS NULL AND week_start<NEW.week_end AND week_end>NEW.week_start) BEGIN SELECT RAISE(ABORT,'week already confirmed'); END;
CREATE TRIGGER tr_v11_week_delete BEFORE DELETE ON weekly_attendance_confirmations
        WHEN 1 BEGIN SELECT RAISE(ABORT,'revoke week first'); END;
CREATE TRIGGER tr_v11_week_update BEFORE UPDATE ON weekly_attendance_confirmations
        WHEN OLD.revoked_at IS NOT NULL
      OR NEW.revoked_at IS NULL OR OLD.employee_id<>NEW.employee_id OR OLD.week_start<>NEW.week_start
      OR OLD.week_end<>NEW.week_end OR OLD.confirmed_at<>NEW.confirmed_at OR OLD.confirmed_by<>NEW.confirmed_by
      OR OLD.confirmation_id<>NEW.confirmation_id BEGIN SELECT RAISE(ABORT,'invalid week revocation'); END;
CREATE TRIGGER tr_v11_lock_attendance_records_INSERT BEFORE INSERT ON attendance_records
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=max(NEW.work_date,coalesce(date(NEW.check_out_at-1,'unixepoch','+9 hours'),NEW.work_date)) AND l.last_day>=NEW.work_date ) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_attendance_records_UPDATE BEFORE UPDATE ON attendance_records
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=max(OLD.work_date,coalesce(date(OLD.check_out_at-1,'unixepoch','+9 hours'),OLD.work_date)) AND l.last_day>=OLD.work_date ) OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=max(NEW.work_date,coalesce(date(NEW.check_out_at-1,'unixepoch','+9 hours'),NEW.work_date)) AND l.last_day>=NEW.work_date ) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_attendance_records_DELETE BEFORE DELETE ON attendance_records
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=max(OLD.work_date,coalesce(date(OLD.check_out_at-1,'unixepoch','+9 hours'),OLD.work_date)) AND l.last_day>=OLD.work_date ) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_break_records_INSERT BEFORE INSERT ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=NEW.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_break_records_UPDATE BEFORE UPDATE ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=OLD.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) OR EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=NEW.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_break_records_DELETE BEFORE DELETE ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=OLD.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_schedules_INSERT BEFORE INSERT ON work_schedules
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=max(NEW.work_date,coalesce(date(NEW.end_at-1,'unixepoch','+9 hours'),NEW.work_date)) AND l.last_day>=NEW.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=NEW.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=NEW.work_date) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_schedules_UPDATE BEFORE UPDATE ON work_schedules
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=max(OLD.work_date,coalesce(date(OLD.end_at-1,'unixepoch','+9 hours'),OLD.work_date)) AND l.last_day>=OLD.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=OLD.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=OLD.work_date) OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=max(NEW.work_date,coalesce(date(NEW.end_at-1,'unixepoch','+9 hours'),NEW.work_date)) AND l.last_day>=NEW.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=NEW.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=NEW.work_date) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_schedules_DELETE BEFORE DELETE ON work_schedules
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=max(OLD.work_date,coalesce(date(OLD.end_at-1,'unixepoch','+9 hours'),OLD.work_date)) AND l.last_day>=OLD.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=OLD.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=OLD.work_date) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_schedule_substitutions_INSERT BEFORE INSERT ON work_schedule_substitutions
        WHEN EXISTS(SELECT 1 FROM work_schedules s WHERE s.schedule_id IN
            (NEW.original_schedule_id,NEW.replacement_schedule_id) AND EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=s.employee_id
            AND l.first_day<=max(s.work_date,coalesce(date(s.end_at-1,'unixepoch','+9 hours'),s.work_date)) AND l.last_day>=s.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=s.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=s.work_date)) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_schedule_substitutions_UPDATE BEFORE UPDATE ON work_schedule_substitutions
        WHEN EXISTS(SELECT 1 FROM work_schedules s WHERE s.schedule_id IN
            (OLD.original_schedule_id,OLD.replacement_schedule_id) AND EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=s.employee_id
            AND l.first_day<=max(s.work_date,coalesce(date(s.end_at-1,'unixepoch','+9 hours'),s.work_date)) AND l.last_day>=s.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=s.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=s.work_date)) OR EXISTS(SELECT 1 FROM work_schedules s WHERE s.schedule_id IN
            (NEW.original_schedule_id,NEW.replacement_schedule_id) AND EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=s.employee_id
            AND l.first_day<=max(s.work_date,coalesce(date(s.end_at-1,'unixepoch','+9 hours'),s.work_date)) AND l.last_day>=s.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=s.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=s.work_date)) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_schedule_substitutions_DELETE BEFORE DELETE ON work_schedule_substitutions
        WHEN EXISTS(SELECT 1 FROM work_schedules s WHERE s.schedule_id IN
            (OLD.original_schedule_id,OLD.replacement_schedule_id) AND EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=s.employee_id
            AND l.first_day<=max(s.work_date,coalesce(date(s.end_at-1,'unixepoch','+9 hours'),s.work_date)) AND l.last_day>=s.work_date ) OR EXISTS(SELECT 1 FROM attendance_records ar WHERE ar.employee_id=s.employee_id
                     AND ar.confirmed_at IS NOT NULL AND ar.work_date=s.work_date)) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_attendance_allocations_INSERT BEFORE INSERT ON attendance_allocations
        WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=NEW.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_attendance_allocations_UPDATE BEFORE UPDATE ON attendance_allocations
        WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=OLD.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) OR EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=NEW.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_attendance_allocations_DELETE BEFORE DELETE ON attendance_allocations
        WHEN EXISTS(SELECT 1 FROM attendance_records r WHERE r.record_id=OLD.record_id
          AND (r.confirmed_at IS NOT NULL OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=r.employee_id
            AND l.first_day<=max(r.work_date,coalesce(date(r.check_out_at-1,'unixepoch','+9 hours'),r.work_date)) AND l.last_day>=r.work_date ))) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_day_status_INSERT BEFORE INSERT ON work_day_status
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=NEW.work_date AND l.last_day>=NEW.work_date AND l.kind<>'DAY') BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_day_status_UPDATE BEFORE UPDATE ON work_day_status
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=OLD.work_date AND l.last_day>=OLD.work_date AND l.kind<>'DAY') OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=NEW.work_date AND l.last_day>=NEW.work_date AND l.kind<>'DAY') BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_work_day_status_DELETE BEFORE DELETE ON work_day_status
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=OLD.work_date AND l.last_day>=OLD.work_date AND l.kind<>'DAY') BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_employee_leaves_INSERT BEFORE INSERT ON employee_leaves
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=NEW.end_date AND l.last_day>=NEW.start_date ) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_employee_leaves_UPDATE BEFORE UPDATE ON employee_leaves
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=OLD.end_date AND l.last_day>=OLD.start_date ) OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=NEW.end_date AND l.last_day>=NEW.start_date ) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_employee_leaves_DELETE BEFORE DELETE ON employee_leaves
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=OLD.end_date AND l.last_day>=OLD.start_date ) BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_weekly_attendance_confirmations_INSERT BEFORE INSERT ON weekly_attendance_confirmations
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=date(NEW.week_end,'-1 day') AND l.last_day>=NEW.week_start AND l.kind='PAYROLL') BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_weekly_attendance_confirmations_UPDATE BEFORE UPDATE ON weekly_attendance_confirmations
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=date(OLD.week_end,'-1 day') AND l.last_day>=OLD.week_start AND l.kind='PAYROLL') OR EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=NEW.employee_id
            AND l.first_day<=date(NEW.week_end,'-1 day') AND l.last_day>=NEW.week_start AND l.kind='PAYROLL') BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_lock_weekly_attendance_confirmations_DELETE BEFORE DELETE ON weekly_attendance_confirmations
        WHEN EXISTS(SELECT 1 FROM v_attendance_locks l WHERE l.employee_id=OLD.employee_id
            AND l.first_day<=date(OLD.week_end,'-1 day') AND l.last_day>=OLD.week_start AND l.kind='PAYROLL') BEGIN SELECT RAISE(ABORT,'attendance period locked'); END;
CREATE TRIGGER tr_v11_locked_record BEFORE UPDATE ON attendance_records
        WHEN OLD.confirmed_at IS NOT NULL AND (NEW.confirmed_at IS NOT NULL OR
      NEW.review_reason IS NOT OLD.review_reason) BEGIN SELECT RAISE(ABORT,'unconfirm record separately'); END;
CREATE TRIGGER tr_v11_allocated_record BEFORE UPDATE ON attendance_records
        WHEN EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id=OLD.record_id)
        AND (NEW.check_in_at<>OLD.check_in_at OR NEW.check_out_at IS NOT OLD.check_out_at
        OR NEW.work_date<>OLD.work_date OR NEW.status<>OLD.status
        OR NEW.no_break_confirmed<>OLD.no_break_confirmed) BEGIN SELECT RAISE(ABORT,'remove allocations first'); END;
CREATE TRIGGER tr_v11_break_allocated_INSERT BEFORE INSERT ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id=NEW.record_id) BEGIN SELECT RAISE(ABORT,'remove allocations first'); END;
CREATE TRIGGER tr_v11_break_allocated_UPDATE BEFORE UPDATE ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id=OLD.record_id) OR EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id=NEW.record_id) BEGIN SELECT RAISE(ABORT,'remove allocations first'); END;
CREATE TRIGGER tr_v11_break_allocated_DELETE BEFORE DELETE ON break_records
        WHEN EXISTS(SELECT 1 FROM attendance_allocations WHERE record_id=OLD.record_id) BEGIN SELECT RAISE(ABORT,'remove allocations first'); END;
CREATE TRIGGER tr_v11_day_delete BEFORE DELETE ON work_day_status
        WHEN OLD.confirmed_at IS NOT NULL BEGIN SELECT RAISE(ABORT,'day confirmed'); END;
CREATE TRIGGER tr_v11_day_update BEFORE UPDATE ON work_day_status
        WHEN OLD.confirmed_at IS NOT NULL AND (NEW.confirmed_at IS NOT NULL OR OLD.day_status_id IS NOT NEW.day_status_id OR OLD.employee_id IS NOT NEW.employee_id OR OLD.work_date IS NOT NEW.work_date OR OLD.day_type IS NOT NEW.day_type OR OLD.attendance_status IS NOT NEW.attendance_status OR OLD.counts_as_attended IS NOT NEW.counts_as_attended OR OLD.late_seconds IS NOT NEW.late_seconds OR OLD.early_leave_seconds IS NOT NEW.early_leave_seconds OR OLD.leave_type IS NOT NEW.leave_type OR OLD.reason IS NOT NEW.reason OR OLD.reviewed_at IS NOT NEW.reviewed_at OR OLD.reviewed_by IS NOT NEW.reviewed_by) BEGIN SELECT RAISE(ABORT,'unconfirm day separately'); END;
ALTER TABLE minimum_wages ADD COLUMN source_title TEXT;
ALTER TABLE minimum_wages ADD COLUMN verified_on TEXT;
ALTER TABLE minimum_wages ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE minimum_wages ADD COLUMN revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1);
ALTER TABLE minimum_wages ADD COLUMN updated_by TEXT REFERENCES admin_users(admin_id);
ALTER TABLE minimum_wages ADD COLUMN updated_at INTEGER;
ALTER TABLE minimum_wages ADD COLUMN previous_rule_id TEXT REFERENCES minimum_wages(wage_rule_id);
CREATE TABLE minimum_wage_versions(
        wage_rule_id TEXT NOT NULL REFERENCES minimum_wages(wage_rule_id),
        revision INTEGER NOT NULL, effective_from TEXT NOT NULL, effective_to TEXT NOT NULL,
        hourly_wage_krw INTEGER NOT NULL, source_url TEXT NOT NULL, source_title TEXT,
        verified_on TEXT, note TEXT NOT NULL, updated_by TEXT REFERENCES admin_users(admin_id),
        recorded_at INTEGER NOT NULL, previous_rule_id TEXT,
        PRIMARY KEY(wage_rule_id,revision)) STRICT;
CREATE TABLE incentive_policies(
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
        created_at INTEGER NOT NULL DEFAULT(unixepoch()), UNIQUE(branch_id,effective_from)) STRICT;
CREATE TABLE attendance_incentives(
        incentive_id TEXT PRIMARY KEY, employee_id TEXT NOT NULL REFERENCES employees(employee_id),
        policy_id TEXT REFERENCES incentive_policies(policy_id),
        period_start TEXT NOT NULL, period_end TEXT NOT NULL CHECK(period_end>period_start),
        revision INTEGER NOT NULL CHECK(revision>=1),
        eligibility TEXT NOT NULL CHECK(eligibility IN('ELIGIBLE','INELIGIBLE','REVIEW')),
        eligible_seconds INTEGER CHECK(eligible_seconds>=0),
        amount_krw INTEGER CHECK(amount_krw>=0),
        input_snapshot_json TEXT NOT NULL CHECK(json_valid(input_snapshot_json)),
        reason TEXT NOT NULL,created_at INTEGER NOT NULL DEFAULT(unixepoch()),
        UNIQUE(employee_id,period_start,period_end,revision)) STRICT;
CREATE TABLE payroll_policy_snapshots(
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
        FOREIGN KEY(wage_rule_id,wage_revision) REFERENCES minimum_wage_versions(wage_rule_id,revision)) STRICT;
CREATE INDEX ix_policy_final_period ON payroll(period_start,period_end) WHERE status='FINAL';
CREATE INDEX ix_policy_incentive_employee ON attendance_incentives(employee_id,period_start);
INSERT INTO minimum_wage_versions SELECT wage_rule_id,revision,effective_from,effective_to,
        hourly_wage_krw,source_url,source_title,verified_on,note,updated_by,created_at,previous_rule_id
        FROM minimum_wages;
CREATE TRIGGER tr_wage_require_source BEFORE INSERT ON minimum_wages
        WHEN coalesce(length(trim(NEW.source_title)),0)=0 OR length(trim(NEW.source_url))=0
          OR NEW.verified_on IS NULL OR date(NEW.verified_on,'+0 days') IS NOT NEW.verified_on
        BEGIN SELECT RAISE(ABORT,'source required'); END;
CREATE TRIGGER tr_wage_keep BEFORE DELETE ON minimum_wages
        BEGIN SELECT RAISE(ABORT,'retain wage history'); END;
CREATE TRIGGER tr_minimum_wage_versions_UPDATE BEFORE UPDATE ON minimum_wage_versions
            BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END;
CREATE TRIGGER tr_minimum_wage_versions_DELETE BEFORE DELETE ON minimum_wage_versions
            BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END;
CREATE TRIGGER tr_payroll_policy_snapshots_UPDATE BEFORE UPDATE ON payroll_policy_snapshots
            BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END;
CREATE TRIGGER tr_payroll_policy_snapshots_DELETE BEFORE DELETE ON payroll_policy_snapshots
            BEGIN SELECT RAISE(ABORT,'immutable snapshot'); END;
CREATE TRIGGER tr_incentive_period_INSERT BEFORE INSERT ON incentive_policies
        WHEN EXISTS(SELECT 1 FROM incentive_policies p WHERE p.branch_id=NEW.branch_id 
          AND (NEW.effective_to IS NULL OR p.effective_from<NEW.effective_to)
          AND (p.effective_to IS NULL OR NEW.effective_from<p.effective_to))
        BEGIN SELECT RAISE(ABORT,'incentive period overlap'); END;
CREATE TRIGGER tr_wage_check_INSERT BEFORE INSERT ON minimum_wages
        WHEN NEW.revision<>1 OR EXISTS(SELECT 1 FROM minimum_wages WHERE wage_rule_id=NEW.wage_rule_id) OR date(NEW.effective_from,'+0 days') IS NOT NEW.effective_from
          OR date(NEW.effective_to,'+0 days') IS NOT NEW.effective_to
          OR NEW.updated_by IS NULL OR NEW.updated_at IS NULL
          OR EXISTS(SELECT 1 FROM payroll p WHERE p.status='FINAL' AND p.period_start<NEW.effective_to AND NEW.effective_from<p.period_end)
        BEGIN SELECT RAISE(ABORT,'invalid or locked wage policy'); END;
CREATE TRIGGER tr_wage_history_INSERT AFTER INSERT ON minimum_wages
        BEGIN INSERT INTO minimum_wage_versions VALUES(NEW.wage_rule_id,NEW.revision,
          NEW.effective_from,NEW.effective_to,NEW.hourly_wage_krw,NEW.source_url,
          NEW.source_title,NEW.verified_on,NEW.note,NEW.updated_by,NEW.updated_at,NEW.previous_rule_id); END;
CREATE TRIGGER tr_incentive_period_UPDATE BEFORE UPDATE ON incentive_policies
        WHEN EXISTS(SELECT 1 FROM incentive_policies p WHERE p.branch_id=NEW.branch_id AND p.policy_id<>OLD.policy_id
          AND (NEW.effective_to IS NULL OR p.effective_from<NEW.effective_to)
          AND (p.effective_to IS NULL OR NEW.effective_from<p.effective_to))
        BEGIN SELECT RAISE(ABORT,'incentive period overlap'); END;
CREATE TRIGGER tr_wage_check_UPDATE BEFORE UPDATE ON minimum_wages
        WHEN NEW.revision<>OLD.revision+1 OR NEW.wage_rule_id<>OLD.wage_rule_id
          OR NEW.effective_from<>OLD.effective_from OR NEW.created_at<>OLD.created_at
          OR NEW.previous_rule_id IS NOT OLD.previous_rule_id OR date(NEW.effective_from,'+0 days') IS NOT NEW.effective_from
          OR date(NEW.effective_to,'+0 days') IS NOT NEW.effective_to
          OR NEW.updated_by IS NULL OR NEW.updated_at IS NULL
          OR EXISTS(SELECT 1 FROM payroll p WHERE p.status='FINAL' AND (p.period_start<max(OLD.effective_to,NEW.effective_to) AND NEW.effective_from<p.period_end
              AND (OLD.hourly_wage_krw<>NEW.hourly_wage_krw
                   OR (OLD.effective_to<>NEW.effective_to AND min(OLD.effective_to,NEW.effective_to)<p.period_end))))
        BEGIN SELECT RAISE(ABORT,'invalid or locked wage policy'); END;
CREATE TRIGGER tr_wage_history_UPDATE AFTER UPDATE ON minimum_wages
        BEGIN INSERT INTO minimum_wage_versions VALUES(NEW.wage_rule_id,NEW.revision,
          NEW.effective_from,NEW.effective_to,NEW.hourly_wage_krw,NEW.source_url,
          NEW.source_title,NEW.verified_on,NEW.note,NEW.updated_by,NEW.updated_at,NEW.previous_rule_id); END;
PRAGMA user_version = 12;
COMMIT;
