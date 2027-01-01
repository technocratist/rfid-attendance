"""Internal repositories bound to a branch-checked employee in one transaction."""
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True)
class Leave:
    key:str
    employee:str
    first:str
    last:str
    kind:str
    status:str
    counts:int | None
    revision:int


class LeaveRepository:
    def __init__(self,c,emp):
        self.c,self.emp=c,emp

    def rows(self,first="0001-01-01",last="9999-12-31"):
        return tuple(Leave(*r) for r in self.c.execute("""SELECT leave_id,employee_id,start_date,
          end_date,leave_type,status,counts_as_attended,revision FROM employee_leaves
          WHERE employee_id=? AND start_date<=? AND end_date>=? ORDER BY start_date DESC,leave_id""",
          (self.emp,last,first)))

    def write(self,old,first,last,kind,status,counts,reason,admin):
        fields=(first,last,kind,status,counts,reason)
        if old:
            key=old.key
            self.c.execute("""UPDATE employee_leaves SET start_date=?,end_date=?,leave_type=?,status=?,
             counts_as_attended=?,reason=?,revision=revision+1 WHERE leave_id=? AND employee_id=? AND revision=?""",
             (*fields,key,self.emp,old.revision))
        else:
            key=str(uuid4())
            self.c.execute("""INSERT INTO employee_leaves(start_date,end_date,leave_type,status,
              counts_as_attended,reason,leave_id,employee_id,created_by) VALUES(?,?,?,?,?,?,?,?,?)""",
              (*fields,key,self.emp,admin))
        return next(x for x in self.rows(first,last) if x.key==key)


@dataclass(frozen=True)
class Portion:
    schedule:str
    start:int
    end:int
    rest:int
    kind:str

    @property
    def net(self):
        return self.end-self.start-self.rest


class WorkAllocationRepository:
    def __init__(self,c,record):
        self.c,self.record=c,record

    def rows(self):
        return tuple((r[0],Portion(*r[1:])) for r in self.c.execute("""SELECT allocation_id,
            schedule_id,start_at,end_at,break_seconds,kind FROM attendance_allocations
            WHERE record_id=? ORDER BY start_at""",(self.record,)))

    def replace(self,parts,admin):
        self.c.execute("DELETE FROM attendance_allocations WHERE record_id=?",(self.record,))
        self.c.executemany("""INSERT INTO attendance_allocations(allocation_id,record_id,
            schedule_id,start_at,end_at,break_seconds,kind,created_by) VALUES(?,?,?,?,?,?,?,?)""",
            [(str(uuid4()),self.record,p.schedule,p.start,p.end,p.rest,p.kind,admin) for p in parts])
