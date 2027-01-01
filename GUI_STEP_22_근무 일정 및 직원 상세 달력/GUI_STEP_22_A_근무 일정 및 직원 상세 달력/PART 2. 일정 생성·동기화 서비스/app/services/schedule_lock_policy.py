"""Fail-closed protection against modifying schedules with actual/settled facts."""
from datetime import timedelta
from app.services.schedule_generation_policy import day_epoch,parse_day

class ScheduleLockPolicy:
    def __init__(self,conn,branch_id,employee_id,*,today,as_of):
        self.conn=conn
        self.branch=branch_id
        self.employee=employee_id
        self.today=today
        self.as_of=as_of

    def reasons(self, data, *, existing=None):
        day=data.work_date
        first=parse_day(day)
        # Both the start date and the calendar day reached by a cross-midnight shift.
        day_start=day_epoch(first)
        last=(first+timedelta(days=1) if data.end_at>day_start+86400 else first).isoformat()
        reasons=[]
        if existing is not None and day<self.today.isoformat():
            reasons.append("PAST_SCHEDULE")
        # Include work_date and actual overlap: an OPEN RFID session, a review
        # or an overnight session must not be silently rewritten.
        row=self.conn.execute("""SELECT 1 FROM attendance_records r
          WHERE r.branch_id=? AND r.employee_id=? AND
            (r.work_date BETWEEN ? AND ? OR (r.check_in_at<? AND
              coalesce(r.check_out_at,max(r.check_in_at+1,?))>?)) LIMIT 1""",
          (self.branch,self.employee,day,last,data.end_at,self.as_of,data.start_at)).fetchone()
        if row:
            reasons.append("ATTENDANCE_EXISTS")
        if self.conn.execute("""SELECT 1 FROM work_day_status
             WHERE employee_id=? AND work_date BETWEEN ? AND ?
             AND (reviewed_at IS NOT NULL OR attendance_status NOT IN ('PENDING','REVIEW'))
             LIMIT 1""",(self.employee,day,last)).fetchone():
            reasons.append("DAY_REVIEWED")
        if self.conn.execute("""SELECT 1 FROM attendance_event_reviews v
             JOIN attendance_events e ON e.event_id=v.event_id
             JOIN card_assignments a ON a.assignment_id=e.assignment_id
             WHERE e.branch_id=? AND a.employee_id=? AND e.tagged_at>=?
             AND e.tagged_at<? LIMIT 1""",
             (self.branch,self.employee,day_start,day_epoch(first)+(172800 if last!=day else 86400))).fetchone():
            reasons.append("EVENT_REVIEWED")
        if self.conn.execute("""SELECT 1 FROM payroll
             WHERE branch_id=? AND employee_id=? AND status='FINAL'
             AND period_start<=? AND period_end>? LIMIT 1""",
             (self.branch,self.employee,last,day)).fetchone():
            reasons.append("FINAL_PAYROLL")
        if existing is not None and self.conn.execute("""SELECT 1 FROM work_schedule_substitutions
             WHERE status='ACTIVE' AND (original_schedule_id=? OR replacement_schedule_id=?) LIMIT 1""",
             (existing.schedule_id,existing.schedule_id)).fetchone():
            reasons.append("SUBSTITUTION_LINKED")
        return tuple(reasons)
