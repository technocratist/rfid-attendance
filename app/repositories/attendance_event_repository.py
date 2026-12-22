"""Append-only RFID evidence. Transaction belongs to Service."""
from uuid import uuid4

class AttendanceEventRepository:
    def __init__(self, conn):
        self.conn = conn

    def insert(self, branch_id, device_id, scan, outcome, reason, assignment_id=None, *, clock_quality="LOCAL"):
        event_id = str(uuid4())
        self.conn.execute('''INSERT INTO attendance_events
            (event_id, branch_id, device_id, assignment_id, raw_uid,
             normalized_uid, tagged_at, input_source, outcome, reason, clock_quality)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (event_id, branch_id, device_id, assignment_id, scan.raw_uid,
             scan.normalized_uid, scan.tagged_at, scan.input_source, outcome, reason, clock_quality))
        return event_id

    def latest_transition(self, branch_id, employee_id):
        return self.conn.execute('''SELECT max(ev.tagged_at) FROM attendance_events ev
            JOIN card_assignments a ON a.assignment_id=ev.assignment_id
            WHERE ev.branch_id=? AND a.employee_id=?
            AND ev.outcome IN ('CHECK_IN','CHECK_OUT')''', (branch_id, employee_id)).fetchone()[0]

    def latest_debounce(self, branch_id, employee_id):
        """Persisted sliding window, including rejected duplicate scans."""
        return self.conn.execute('''SELECT max(ev.tagged_at) FROM attendance_events ev
            JOIN card_assignments a ON a.assignment_id=ev.assignment_id
            WHERE ev.branch_id=? AND a.employee_id=? AND ev.input_source='HID'
            AND ev.outcome IN ('CHECK_IN','CHECK_OUT','DUPLICATE')''',
            (branch_id, employee_id)).fetchone()[0]

    def latest_local_device_time(self, branch_id, device_id):
        """Exclude quarantined timestamps so a future jump cannot poison this check."""
        return self.conn.execute("""
            SELECT max(tagged_at) FROM attendance_events
            WHERE branch_id=? AND device_id=? AND clock_quality IN ('LOCAL','VERIFIED')
        """, (branch_id, device_id)).fetchone()[0]
