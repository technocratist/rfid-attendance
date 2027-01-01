"""Additive v8 -> v9 schedule storage; no data generation or attendance writes."""

WORK_SCHEDULE_COLUMNS = frozenset({"term_id", "source", "break_start_at", "break_end_at", "revision"})
SUBSTITUTION_COLUMNS = frozenset({"substitution_id", "original_schedule_id", "replacement_schedule_id",
                                 "status", "reason", "created_at", "created_by", "cancelled_at", "cancelled_by"})

WORK_SCHEDULE_SQL = (
    """CREATE TABLE work_schedule_templates (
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
    ) STRICT""",
    """ALTER TABLE work_schedules ADD COLUMN term_id TEXT REFERENCES employment_terms(term_id)""",
    """ALTER TABLE work_schedules ADD COLUMN source TEXT NOT NULL DEFAULT 'LEGACY'
         CHECK(source IN ('LEGACY','GENERATED','MANUAL'))""",
    """ALTER TABLE work_schedules ADD COLUMN break_start_at INTEGER""",
    """ALTER TABLE work_schedules ADD COLUMN break_end_at INTEGER""",
    """ALTER TABLE work_schedules ADD COLUMN revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1)""",
    "CREATE UNIQUE INDEX uq_work_schedule_active_interval ON work_schedules(employee_id,start_at,end_at) WHERE status='PLANNED'",
    "CREATE INDEX ix_work_schedule_term_date ON work_schedules(term_id,work_date)",
    "CREATE INDEX ix_event_reviews_record ON attendance_event_reviews(record_id)",
    """CREATE TABLE work_schedule_substitutions (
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
    ) STRICT""",
    "CREATE UNIQUE INDEX uq_work_substitution_active_replacement ON work_schedule_substitutions(replacement_schedule_id) WHERE status='ACTIVE'",
    "CREATE INDEX ix_work_substitution_original ON work_schedule_substitutions(original_schedule_id,status)",
)

# Explicit template rows are the only source for unequal weekdays. Legacy
# uniform detail columns deliberately remain independent.
_TEMPLATE_PARENT = """NOT EXISTS(SELECT 1 FROM employment_terms t WHERE t.term_id=NEW.term_id
         AND t.schedule_type='FIXED' AND t.conditions_confirmed=1
         AND t.work_weekday_mask IS NULL AND t.daily_scheduled_seconds IS NULL
         AND t.weekly_contract_days IS NOT NULL AND t.weekly_contract_seconds>0)"""
for event in ("INSERT", "UPDATE"):
    exclude = " AND NOT (s.term_id=OLD.term_id AND s.weekday=OLD.weekday)" if event == "UPDATE" else ""
    # Intervals in a Monday-origin seven-day cycle, testing the wrap to next week.
    conflict = " OR ".join(
        f"(s.weekday*1440+s.work_start_minute+({week})<NEW.weekday*1440+NEW.work_end_minute "
        f"AND NEW.weekday*1440+NEW.work_start_minute<s.weekday*1440+s.work_end_minute+({week}))"
        for week in (-10080,0,10080))
    WORK_SCHEDULE_SQL += (f"""CREATE TRIGGER tr_weekday_template_{event.lower()} BEFORE {event} ON work_schedule_templates
        WHEN {_TEMPLATE_PARENT}
        OR EXISTS(SELECT 1 FROM work_schedule_templates s WHERE s.term_id=NEW.term_id{exclude}
                  AND ({conflict}))
        BEGIN SELECT RAISE(ABORT,'Invalid or overlapping weekday template'); END""",)
WORK_SCHEDULE_SQL += (
    """CREATE TRIGGER tr_weekday_template_term_update BEFORE UPDATE ON employment_terms
       WHEN EXISTS(SELECT 1 FROM work_schedule_templates s WHERE s.term_id=OLD.term_id)
       AND (NEW.term_id<>OLD.term_id OR NEW.employee_id<>OLD.employee_id OR NEW.schedule_type<>'FIXED'
       OR NEW.conditions_confirmed<>1 OR NEW.work_weekday_mask IS NOT NULL
       OR NEW.daily_scheduled_seconds IS NOT NULL OR NEW.weekly_contract_days IS NOT OLD.weekly_contract_days
       OR NEW.weekly_contract_seconds IS NOT OLD.weekly_contract_seconds)
       BEGIN SELECT RAISE(ABORT,'Remove/revalidate templates before changing contract'); END""",
)

# Epoch seconds are KST-local work-date start, no implicit overnight date guess.
# Cancelled rows are history. At insertion/updating enforce one employee's
# half-open planned intervals globally, including neighbouring dates.
_SCHEDULE_INVALID = """NEW.work_date NOT BETWEEN '1970-01-01' AND '9998-12-31'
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
            AND (e.resigned_on IS NULL OR NEW.work_date<=e.resigned_on)))"""
for event in ("INSERT", "UPDATE"):
    exclude = " AND s.schedule_id<>OLD.schedule_id" if event == "UPDATE" else ""
    # Cancellation of legacy rows deliberately does not impose new time/date
    # validation; it changes status + metadata only under the cancel guard.
    invalid = f"({_SCHEDULE_INVALID})" if event=="INSERT" else f"(NEW.status='PLANNED' AND ({_SCHEDULE_INVALID}))"
    WORK_SCHEDULE_SQL += (f"""CREATE TRIGGER tr_work_schedule_{event.lower()} BEFORE {event} ON work_schedules
       WHEN {invalid} OR (NEW.status='PLANNED' AND EXISTS(SELECT 1 FROM work_schedules s
              WHERE s.employee_id=NEW.employee_id AND s.status='PLANNED'{exclude}
                AND s.start_at<NEW.end_at AND NEW.start_at<s.end_at))
       BEGIN SELECT RAISE(ABORT,'Invalid or overlapping work schedule'); END""",)
WORK_SCHEDULE_SQL += (
    """CREATE TRIGGER tr_work_schedule_identity BEFORE UPDATE ON work_schedules
       WHEN NEW.schedule_id<>OLD.schedule_id OR NEW.employee_id<>OLD.employee_id OR NEW.created_at<>OLD.created_at
         OR OLD.status='CANCELLED' OR NEW.revision<>OLD.revision+1
         OR (NEW.status='CANCELLED' AND (NEW.work_date<>OLD.work_date OR NEW.start_at<>OLD.start_at
              OR NEW.end_at<>OLD.end_at OR NEW.term_id IS NOT OLD.term_id OR NEW.source<>OLD.source
              OR NEW.planned_break_seconds<>OLD.planned_break_seconds OR NEW.contracted_seconds<>OLD.contracted_seconds
              OR NEW.schedule_kind<>OLD.schedule_kind OR NEW.break_start_at IS NOT OLD.break_start_at
              OR NEW.break_end_at IS NOT OLD.break_end_at OR NEW.note IS NOT OLD.note))
       BEGIN SELECT RAISE(ABORT,'Invalid or immutable work schedule'); END""",
    """CREATE TRIGGER tr_work_schedule_no_delete BEFORE DELETE ON work_schedules
       BEGIN SELECT RAISE(ABORT,'Cancel work schedule instead'); END""",
    """CREATE TRIGGER tr_work_schedule_term_update BEFORE UPDATE OF employee_id,effective_from,effective_to ON employment_terms
       WHEN EXISTS(SELECT 1 FROM work_schedules s WHERE s.term_id=OLD.term_id AND s.status='PLANNED'
         AND (s.employee_id<>NEW.employee_id OR s.work_date<NEW.effective_from
           OR (NEW.effective_to IS NOT NULL AND s.work_date>=NEW.effective_to)))
       BEGIN SELECT RAISE(ABORT,'Planned schedule outside updated contract'); END""",
    """CREATE TRIGGER tr_work_substitution_insert BEFORE INSERT ON work_schedule_substitutions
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
       BEGIN SELECT RAISE(ABORT,'Invalid or overlapping substitute link'); END""",
    """CREATE TRIGGER tr_work_substitution_update BEFORE UPDATE ON work_schedule_substitutions
       WHEN OLD.status<>'ACTIVE' OR NEW.status<>'CANCELLED'
          OR NEW.substitution_id<>OLD.substitution_id OR NEW.original_schedule_id<>OLD.original_schedule_id
          OR NEW.replacement_schedule_id<>OLD.replacement_schedule_id OR NEW.reason<>OLD.reason
          OR NEW.created_at<>OLD.created_at OR NEW.created_by<>OLD.created_by
       BEGIN SELECT RAISE(ABORT,'Invalid substitute history change'); END""",
    """CREATE TRIGGER tr_work_substitution_no_delete BEFORE DELETE ON work_schedule_substitutions
       BEGIN SELECT RAISE(ABORT,'Cancel substitute link instead'); END""",
    """CREATE TRIGGER tr_work_schedule_linked_guard BEFORE UPDATE ON work_schedules
       WHEN EXISTS(SELECT 1 FROM work_schedule_substitutions l WHERE l.status='ACTIVE'
               AND (l.original_schedule_id=OLD.schedule_id OR l.replacement_schedule_id=OLD.schedule_id))
         AND (NEW.status<>OLD.status OR NEW.work_date<>OLD.work_date OR NEW.start_at<>OLD.start_at
             OR NEW.end_at<>OLD.end_at OR NEW.schedule_kind<>OLD.schedule_kind
             OR NEW.term_id IS NOT OLD.term_id OR NEW.source<>OLD.source
             OR NEW.planned_break_seconds<>OLD.planned_break_seconds OR NEW.contracted_seconds<>OLD.contracted_seconds
             OR NEW.break_start_at IS NOT OLD.break_start_at OR NEW.break_end_at IS NOT OLD.break_end_at)
       BEGIN SELECT RAISE(ABORT,'Active substitute link protects schedule'); END""",
)

# Used by compatibility and migration preflight; include every new object.
import re
WORK_SCHEDULE_OBJECTS = frozenset(
    (match.group(1).lower(), match.group(2)) for sql in WORK_SCHEDULE_SQL
    if (match := re.match(r"CREATE (?:UNIQUE )?(TABLE|INDEX|TRIGGER) (\w+)",sql)))
