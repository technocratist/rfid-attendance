"""Work session persistence; no implicit commit."""
from uuid import uuid4

class AttendanceRecordRepository:
    def __init__(self, conn):
        self.conn = conn

    def get_unclosed(self, branch_id, employee_id):
        if self.conn.execute("PRAGMA user_version").fetchone()[0] in (11, 12):
            return self.conn.execute("""SELECT * FROM attendance_records WHERE branch_id=? AND employee_id=?
                AND check_out_at IS NULL AND status<>'VOID' AND missing_checkout=0""",
                (branch_id, employee_id)).fetchone()
        return self.conn.execute('''SELECT * FROM attendance_records
            WHERE branch_id=? AND employee_id=? AND check_out_at IS NULL
            AND status <> 'VOID' ''', (branch_id, employee_id)).fetchone()

    def detach_missing(self,branch_id,session):
        changed=self.conn.execute("""UPDATE attendance_records SET status='REVIEW',
            missing_checkout=1,review_reason='PREVIOUS_CHECKOUT_MISSING',
            revision=revision+1,updated_at=unixepoch()
            WHERE branch_id=? AND record_id=? AND employee_id=? AND revision=?
            AND status='OPEN' AND check_out_at IS NULL AND confirmed_at IS NULL
            AND missing_checkout=0""",(branch_id,session["record_id"],session["employee_id"],
                                        session["revision"])).rowcount
        if changed!=1:
            raise RuntimeError("Previous session changed during check-in")

    def latest_end(self, branch_id, employee_id):
        return self.conn.execute('''SELECT max(check_out_at) FROM attendance_records
            WHERE branch_id=? AND employee_id=? AND status <> 'VOID' ''',
            (branch_id, employee_id)).fetchone()[0]

    def open(self, branch_id, employee_id, work_date, tagged_at, event_id):
        record_id = str(uuid4())
        if self.conn.execute("PRAGMA user_version").fetchone()[0] in (11, 12):
            self.conn.execute("""INSERT INTO attendance_records
                (record_id,branch_id,employee_id,work_date,check_in_at,check_in_event_id,status,entry_source)
                VALUES(?,?,?,?,?,?,'OPEN','RFID')""",(record_id,branch_id,employee_id,work_date,tagged_at,event_id))
            return record_id
        self.conn.execute('''INSERT INTO attendance_records
            (record_id, branch_id, employee_id, work_date, check_in_at, check_in_event_id, status)
            VALUES (?, ?, ?, ?, ?, ?, 'OPEN')''',
            (record_id, branch_id, employee_id, work_date, tagged_at, event_id))
        return record_id

    def close(self, branch_id, record_id, tagged_at, event_id):
        cursor = self.conn.execute('''UPDATE attendance_records SET check_out_at=?,
            check_out_event_id=?, status='COMPLETED', updated_at=unixepoch(), revision=revision+1
            WHERE branch_id=? AND record_id=? AND status='OPEN' AND check_out_at IS NULL''',
            (tagged_at, event_id, branch_id, record_id))
        if cursor.rowcount != 1:
            raise RuntimeError('Session changed unexpectedly')
