"""v8: exact card states, canonical UID uniqueness and one-time incident replacement."""
CARD_TABLE_SQL = """CREATE TABLE rfid_cards_new (
    card_id TEXT PRIMARY KEY,
    branch_id TEXT NOT NULL REFERENCES branches(branch_id),
    uid TEXT NOT NULL CHECK(length(uid) BETWEEN 1 AND 128),
    card_number TEXT NOT NULL CHECK(length(trim(card_number)) > 0),
    status TEXT NOT NULL DEFAULT 'ENABLED'
        CHECK(status IN ('ENABLED','DISABLED','LOST','DAMAGED','DEFECTIVE','RETIRED')),
    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(branch_id, uid), UNIQUE(card_id, branch_id)
) STRICT"""
CLOSE_GUARD_SQL = """CREATE TRIGGER cards_close_assignment_first BEFORE UPDATE OF status ON rfid_cards
WHEN NEW.status IN ('LOST','DAMAGED','DEFECTIVE','RETIRED')
  AND EXISTS(SELECT 1 FROM card_assignments WHERE card_id=OLD.card_id AND returned_at IS NULL)
BEGIN SELECT RAISE(ABORT,'return assignment before invalidating card'); END"""
CARD_STATE_SQL = (
    """CREATE UNIQUE INDEX uq_card_canonical_uid ON rfid_cards
       (branch_id, upper(trim(uid,char(32)||char(9)||char(13)||char(10))))""",
    """CREATE TRIGGER tr_card_v8_terminal BEFORE UPDATE OF status ON rfid_cards
       WHEN OLD.status IN ('LOST','DAMAGED','DEFECTIVE','RETIRED') AND NEW.status<>OLD.status
       BEGIN SELECT RAISE(ABORT,'invalidated physical cards cannot be reactivated'); END""",
    """CREATE TABLE rfid_card_incidents (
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
       ) STRICT""",
    """CREATE TRIGGER tr_card_incident_insert BEFORE INSERT ON rfid_card_incidents
       WHEN NEW.replacement_assignment_id IS NOT NULL OR NOT EXISTS(
         SELECT 1 FROM rfid_cards c WHERE c.card_id=NEW.card_id AND c.branch_id=NEW.branch_id AND c.status=NEW.status)
       OR (NEW.assignment_id IS NOT NULL AND NOT EXISTS(
         SELECT 1 FROM card_assignments a WHERE a.assignment_id=NEW.assignment_id
         AND a.branch_id=NEW.branch_id AND a.card_id=NEW.card_id AND a.returned_at=NEW.reported_at
         AND a.returned_by=NEW.reported_by))
       BEGIN SELECT RAISE(ABORT,'incident source does not match returned card'); END""",
    """CREATE TRIGGER tr_card_incident_replacement BEFORE UPDATE ON rfid_card_incidents
       WHEN OLD.replacement_assignment_id IS NOT NULL OR NEW.replacement_assignment_id IS NULL
       OR NEW.incident_id<>OLD.incident_id OR NEW.branch_id<>OLD.branch_id OR NEW.card_id<>OLD.card_id
       OR NEW.assignment_id IS NOT OLD.assignment_id OR NEW.status<>OLD.status
       OR NEW.reported_at<>OLD.reported_at OR NEW.reported_by<>OLD.reported_by OR NEW.reason<>OLD.reason
       OR NOT EXISTS(SELECT 1 FROM card_assignments new_a JOIN card_assignments old_a
          ON old_a.employee_id=new_a.employee_id AND old_a.branch_id=new_a.branch_id
          WHERE old_a.assignment_id=OLD.assignment_id AND new_a.assignment_id=NEW.replacement_assignment_id
            AND new_a.branch_id=OLD.branch_id AND new_a.card_id<>OLD.card_id
            AND new_a.assigned_at>=OLD.reported_at AND new_a.returned_at IS NULL)
       BEGIN SELECT RAISE(ABORT,'invalid incident replacement'); END""",
    """CREATE TRIGGER tr_card_incident_no_delete BEFORE DELETE ON rfid_card_incidents
       BEGIN SELECT RAISE(ABORT,'incident history is immutable'); END""",
)
