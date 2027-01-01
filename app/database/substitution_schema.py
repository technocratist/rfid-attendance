"""v10. NULL metadata is reserved for historical v9 links."""
COLUMNS = frozenset(("workplace_code", "reason_code", "previous_substitution_id", "cancel_reason"))
OBJECTS = frozenset({("index","uq_substitution_successor"), ("trigger","tr_substitution_metadata"),
                     ("trigger","tr_substitution_cancel"), ("trigger","tr_substitution_history_guard")})
DDL = (
    "ALTER TABLE work_schedule_substitutions ADD COLUMN workplace_code TEXT",
    "ALTER TABLE work_schedule_substitutions ADD COLUMN reason_code TEXT",
    "ALTER TABLE work_schedule_substitutions ADD COLUMN previous_substitution_id TEXT REFERENCES work_schedule_substitutions(substitution_id)",
    "ALTER TABLE work_schedule_substitutions ADD COLUMN cancel_reason TEXT",
    """CREATE UNIQUE INDEX uq_substitution_successor ON work_schedule_substitutions(previous_substitution_id)
       WHERE previous_substitution_id IS NOT NULL""",
    """CREATE TRIGGER tr_substitution_metadata BEFORE INSERT ON work_schedule_substitutions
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
       BEGIN SELECT RAISE(ABORT,'Invalid substitution metadata or predecessor'); END""",
    """CREATE TRIGGER tr_substitution_cancel BEFORE UPDATE ON work_schedule_substitutions
       WHEN NEW.workplace_code IS NOT OLD.workplace_code OR NEW.reason_code IS NOT OLD.reason_code
         OR NEW.previous_substitution_id IS NOT OLD.previous_substitution_id
         OR length(trim(coalesce(NEW.cancel_reason,''))) NOT BETWEEN 1 AND 300
       BEGIN SELECT RAISE(ABORT,'Invalid substitution cancellation'); END""",
    """CREATE TRIGGER tr_substitution_history_guard BEFORE UPDATE ON work_schedules
       WHEN OLD.status='CANCELLED' AND EXISTS (
           SELECT 1 FROM work_schedule_substitutions WHERE replacement_schedule_id=OLD.schedule_id)
       BEGIN SELECT RAISE(ABORT,'Immutable cancelled replacement'); END""",
)
