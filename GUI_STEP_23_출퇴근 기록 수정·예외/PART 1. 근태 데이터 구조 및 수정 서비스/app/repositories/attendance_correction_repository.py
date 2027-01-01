"""Internal v11 stores. Caller supplies authenticated branch and owns the transaction."""
from dataclasses import dataclass
from uuid import uuid4
import json


@dataclass(frozen=True)
class Break:
    start_at: int | None
    end_at: int | None
    duration_seconds: int
    source: str = "MANUAL"
    break_id: str = ""


@dataclass(frozen=True)
class Record:
    record_id: str
    employee_id: str
    work_date: str
    check_in_at: int
    check_out_at: int | None
    status: str
    revision: int
    confirmed_at: int | None
    no_break_confirmed: int
    missing_checkout: int
    entry_source: str
    check_in_event_id: str | None
    check_out_event_id: str | None
    breaks: tuple[Break,...]

    @property
    def worked_seconds(self):
        if self.status=="COMPLETED" and (self.breaks or self.no_break_confirmed):
            return self.check_out_at-self.check_in_at-sum(b.duration_seconds for b in self.breaks)


class AttendanceCorrectionRepository:
    def __init__(self, conn, branch):
        self.conn, self.branch = conn, branch

    def get(self, key):
        row = self.conn.execute("""SELECT record_id,employee_id,work_date,check_in_at,check_out_at,
            status,revision,confirmed_at,no_break_confirmed,missing_checkout,entry_source,
            check_in_event_id,check_out_event_id FROM attendance_records
            WHERE record_id=? AND branch_id=?""",(key,self.branch)).fetchone()
        if row is None:
            return None
        breaks = self.conn.execute("""SELECT start_at,end_at,duration_seconds,source,break_id
            FROM break_records WHERE record_id=? ORDER BY start_at,break_id""",(key,))
        return Record(*row,tuple(Break(*b) for b in breaks))

    def insert(self,key,employee,day,start,end):
        self.conn.execute("""INSERT INTO attendance_records(record_id,employee_id,branch_id,
            work_date,check_in_at,check_out_at,status,entry_source)
            VALUES(?,?,?,?,?,?,'COMPLETED','MANUAL')""",(key,employee,self.branch,day,start,end))

    def update(self,old,day,start,end,status,review,missing,zero):
        return self.conn.execute("""UPDATE attendance_records SET work_date=?,check_in_at=?,
            check_out_at=?,status=?,review_reason=?,missing_checkout=?,no_break_confirmed=?,
            updated_at=unixepoch(),revision=revision+1 WHERE record_id=? AND branch_id=?
            AND revision=? AND confirmed_at IS NULL AND status<>'VOID'""",
            (day,start,end,status,review,missing,zero,old.record_id,self.branch,old.revision)).rowcount

    def replace_breaks(self,key,spans):
        self.conn.execute("""DELETE FROM break_records WHERE record_id=? AND EXISTS(
            SELECT 1 FROM attendance_records WHERE record_id=? AND branch_id=?)""",(key,key,self.branch))
        self.conn.executemany("""INSERT INTO break_records(break_id,record_id,start_at,end_at,duration_seconds,source)
            SELECT ?,record_id,?,?,?,'MANUAL' FROM attendance_records WHERE record_id=? AND branch_id=?""",
            [(str(uuid4()),a,b,b-a,key,self.branch) for a,b in spans])

    def append(self,key,action,before,after,reason,admin):
        def encode(s):
            return json.dumps(s,ensure_ascii=False,sort_keys=True) if s is not None else None
        self.conn.execute("""INSERT INTO attendance_corrections(correction_id,record_id,revision,
            action,before_json,after_json,reason,admin_id) VALUES(?,?,?,?,?,?,?,?)""",
            (str(uuid4()),key,after["revision"],action,encode(before),encode(after),reason,admin))

    def history(self,key):
        return tuple(dict(r) for r in self.conn.execute("""SELECT c.* FROM attendance_corrections c
            JOIN attendance_records r USING(record_id) WHERE r.branch_id=? AND c.record_id=?
            ORDER BY c.revision""",(self.branch,key)))


class AttendanceReviewRepository:
    """Low-level primitives for the later review and confirmation services."""
    def __init__(self,conn,branch):
        self.conn,self.branch=conn,branch

    def search(self,first,last,*,employee=None,status=None):
        return tuple(dict(r) for r in self.conn.execute("""SELECT d.* FROM work_day_status d
            JOIN employees e USING(employee_id) WHERE e.branch_id=? AND d.work_date BETWEEN ? AND ?
            AND (? IS NULL OR d.employee_id=?) AND (? IS NULL OR d.attendance_status=?)
            ORDER BY d.work_date,d.employee_id""",(self.branch,first,last,employee,employee,status,status)))

    def save(self,employee,day,day_type,status,*,revision=None,counts=None,late=None,early=None,leave=None):
        values=(day_type,status,counts,late,early,leave)
        if revision is None:
            return self.conn.execute("""INSERT INTO work_day_status(day_status_id,work_date,day_type,
                attendance_status,counts_as_attended,late_seconds,early_leave_seconds,leave_type,employee_id)
                SELECT ?,?,?,?,?,?,?,?,employee_id FROM employees WHERE employee_id=? AND branch_id=?""",
                (str(uuid4()),day,*values,employee,self.branch)).rowcount
        return self.conn.execute("""UPDATE work_day_status SET day_type=?,attendance_status=?,
            counts_as_attended=?,late_seconds=?,early_leave_seconds=?,leave_type=?,revision=revision+1,
            updated_at=unixepoch() WHERE employee_id=? AND work_date=? AND revision=? AND confirmed_at IS NULL
            AND employee_id IN (SELECT employee_id FROM employees WHERE branch_id=?)""",
            (*values,employee,day,revision,self.branch)).rowcount

    def confirm(self,key,revision,admin):
        return self.conn.execute("""UPDATE work_day_status SET confirmed_at=unixepoch(),confirmed_by=?,
            revision=revision+1,updated_at=unixepoch() WHERE day_status_id=? AND revision=? AND confirmed_at IS NULL
            AND attendance_status NOT IN ('PENDING','REVIEW')
            AND employee_id IN (SELECT employee_id FROM employees WHERE branch_id=?)""",
            (admin,key,revision,self.branch)).rowcount
