"""Additive v5 -> v6 uniform fixed schedule details on versioned contracts."""
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS

SCHEDULE_COLUMNS_SQL = tuple(
    f"ALTER TABLE employment_terms ADD COLUMN {name} INTEGER CHECK({name} IS NULL OR {name} BETWEEN {low} AND {high})"
    for name, low, high in zip(SCHEDULE_DETAIL_FIELDS, (1, 0, 1, 0, 1), (127, 1439, 2878, 2878, 2878))
)
# For a legacy row all five fields must be NULL. For an explicit pattern
# verify the full interval, minute granularity, and all derived aggregates.
_COUNT = "+".join(f"((NEW.work_weekday_mask >> {i}) & 1)" for i in range(7))
_ANY = " OR ".join(f"NEW.{name} IS NOT NULL" for name in SCHEDULE_DETAIL_FIELDS)
_INVALID = f"""({_ANY}) AND (
 NEW.schedule_type <> 'FIXED' OR NEW.conditions_confirmed <> 1
 OR NEW.work_weekday_mask IS NULL OR NEW.work_start_minute IS NULL OR NEW.work_end_minute IS NULL
 OR NEW.work_end_minute <= NEW.work_start_minute OR NEW.work_end_minute >= NEW.work_start_minute + 1440
 OR ((NEW.break_start_minute IS NULL) <> (NEW.break_end_minute IS NULL))
 OR (NEW.break_start_minute IS NOT NULL AND
    (NEW.break_start_minute < NEW.work_start_minute OR NEW.break_end_minute > NEW.work_end_minute
     OR NEW.break_end_minute <= NEW.break_start_minute))
 OR NEW.weekly_contract_days IS NOT ({_COUNT})
 OR NEW.daily_scheduled_seconds IS NOT ((NEW.work_end_minute-NEW.work_start_minute)*60)
 OR NEW.daily_break_seconds IS NOT (coalesce(NEW.break_end_minute-NEW.break_start_minute,0)*60)
 OR NEW.weekly_contract_seconds IS NOT ((NEW.daily_scheduled_seconds-NEW.daily_break_seconds)*NEW.weekly_contract_days)
)"""
SCHEDULE_GUARDS_SQL = tuple(
    f"""CREATE TRIGGER tr_contract_schedule_{event.lower()} BEFORE {event} ON employment_terms
        WHEN {_INVALID}
        BEGIN SELECT RAISE(ABORT,'Invalid contract schedule details'); END"""
    for event in ("INSERT", "UPDATE")
)
