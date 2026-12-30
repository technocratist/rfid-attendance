"""Additive v4 -> v5 contract working-condition schema."""
CONDITION_COLUMNS_SQL = (
    """ALTER TABLE employment_terms ADD COLUMN daily_scheduled_seconds INTEGER
       CHECK(daily_scheduled_seconds IS NULL OR daily_scheduled_seconds BETWEEN 1 AND 86400)""",
    """ALTER TABLE employment_terms ADD COLUMN daily_break_seconds INTEGER
       CHECK(daily_break_seconds IS NULL OR daily_break_seconds BETWEEN 0 AND 86399)""",
    """ALTER TABLE employment_terms ADD COLUMN conditions_confirmed INTEGER NOT NULL DEFAULT 0
       CHECK(conditions_confirmed IN (0,1))""",
)
# Uniform daily baseline is optional; unequal weekdays use the weekly totals
# and will be represented as actual weekday templates in STEP 22.
_INVALID = """((NEW.daily_scheduled_seconds IS NULL) <> (NEW.daily_break_seconds IS NULL))
 OR (NEW.daily_scheduled_seconds IS NOT NULL AND
    (NEW.conditions_confirmed<>1 OR NEW.daily_break_seconds>=NEW.daily_scheduled_seconds
     OR NEW.weekly_contract_days IS NULL OR NEW.weekly_contract_seconds IS NULL
     OR NEW.weekly_contract_seconds<>(NEW.daily_scheduled_seconds-NEW.daily_break_seconds)*NEW.weekly_contract_days))
 OR (NEW.conditions_confirmed=1 AND
    (((NEW.weekly_contract_seconds IS NULL) <> (NEW.weekly_contract_days IS NULL))
     OR (NEW.weekly_contract_seconds IS NOT NULL AND NEW.weekly_contract_seconds<=0)))"""
CONDITION_GUARDS_SQL = tuple(
    f"""CREATE TRIGGER tr_employment_conditions_{event.lower()} BEFORE {event} ON employment_terms
        WHEN {_INVALID}
        BEGIN SELECT RAISE(ABORT,'Invalid employment conditions'); END"""
    for event in ("INSERT", "UPDATE")
)
