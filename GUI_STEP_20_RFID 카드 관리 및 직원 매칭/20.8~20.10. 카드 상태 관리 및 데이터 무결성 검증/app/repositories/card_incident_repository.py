"""v8 incident history, using caller-owned transactions only."""
from app.models.rfid_card import CardIncident, RfidCardConflict


class CardIncidentRepository:
    def __init__(self,conn):
        self.conn=conn

    def get(self,branch,card_id):
        row=self.conn.execute("SELECT * FROM rfid_card_incidents WHERE branch_id=? AND card_id=?",
                              (branch,card_id)).fetchone()
        return CardIncident(**dict(row)) if row is not None else None

    def insert(self,incident):
        self._require_write()
        self.conn.execute("""INSERT INTO rfid_card_incidents
            (incident_id,branch_id,card_id,assignment_id,status,reported_at,reported_by,reason)
            VALUES(?,?,?,?,?,?,?,?)""",(incident.incident_id,incident.branch_id,incident.card_id,
            incident.assignment_id,incident.status,incident.reported_at,incident.reported_by,incident.reason))
        return self.get(incident.branch_id,incident.card_id)

    def complete(self,incident,replacement_assignment_id):
        self._require_write()
        changed=self.conn.execute("""UPDATE rfid_card_incidents SET replacement_assignment_id=?
            WHERE incident_id=? AND branch_id=? AND replacement_assignment_id IS NULL""",
            (replacement_assignment_id,incident.incident_id,incident.branch_id))
        if changed.rowcount!=1:
            raise RfidCardConflict()
        return self.get(incident.branch_id,incident.card_id)

    def has_intervening_assignment(self,incident,employee_id):
        return self.conn.execute("""SELECT 1 FROM card_assignments
            WHERE branch_id=? AND employee_id=? AND assignment_id<>?
              AND (returned_at IS NULL OR assigned_at>=?) LIMIT 1""",
            (incident.branch_id,employee_id,incident.assignment_id,incident.reported_at)).fetchone() is not None

    def _require_write(self):
        if not self.conn.in_transaction or self.conn.execute("PRAGMA foreign_keys").fetchone()[0]!=1:
            raise RuntimeError("Incident writes require caller-owned transaction")
