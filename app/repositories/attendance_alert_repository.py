"""Branch-bound v11 storage. Caller owns the SQLite transaction."""
from uuid import uuid4
import json
from app.repositories.audit_repository import AuditRepository
from app.models.audit import AuditActor

KINDS = {"MISSING_CHECK_IN":"미출근","LATE_CHECK_IN":"지각 출근",
         "MISSING_CHECK_OUT":"퇴근 누락","LONG_WORKING":"장시간 근무"}
STATES = {"ACTIVE":"미해소","RESOLVED":"해소","CANCELLED":"대상 제외"}


def identity(row):
    return (row["employee_id"],row["event_type"],row["schedule_id"],row["segment_start"])


def payload(branch, row, event, notify=True):
    return dict(schema_version=1,event_uuid=row["alert_id"],branch_id=branch,
                event=event,notify=notify,**{key:row[key] for key in (
                "employee_id","schedule_id","record_id","event_type","segment_start",
                "detected_at","resolved_at","status","revision")})


class AttendanceAlertRepository:
    def __init__(self,conn,branch):
        self.conn,self.branch=conn,branch

    def setting(self,key,default):
        row=self.conn.execute("SELECT value_json FROM app_settings WHERE setting_key=?",
                              ("alerts:"+key+":"+self.branch,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self,key,value):
        self.conn.execute("""INSERT INTO app_settings(setting_key,value_json) VALUES(?,?)
            ON CONFLICT(setting_key) DO UPDATE SET value_json=excluded.value_json,updated_at=unixepoch()""",
            ("alerts:"+key+":"+self.branch,json.dumps(value,sort_keys=True)))

    def rows(self,first=None,last=None,keyword="",site=None,kind="",status="",key=None):
        clauses=["e.branch_id=?"]
        params=[self.branch]
        for sql,arg in [("a.segment_start>=?",first),("a.segment_start<?",last),
                        ("coalesce(e.workplace_code,'')=?",site),("a.event_type=?",kind or None),
                        ("a.status=?",status or None),("a.alert_id=?",key)]:
            if arg is not None:
                clauses.append(sql)
                params.append(arg)
        if keyword:
            clauses.append("(instr(e.name,?) OR instr(lower(e.employee_code),lower(?)))")
            params.extend([keyword,keyword])
        return [dict(r) for r in self.conn.execute("""SELECT a.*,e.name,e.employee_code,
            e.workplace_code,coalesce(s.work_date,r.work_date,date(a.segment_start,'unixepoch','+9 hours')) work_date
            FROM attendance_alerts a JOIN employees e USING(employee_id)
            LEFT JOIN work_schedules s ON s.schedule_id=a.schedule_id
            LEFT JOIN attendance_records r ON r.record_id=a.record_id WHERE """+" AND ".join(clauses)+
            " ORDER BY a.detected_at DESC,a.rowid DESC",params) if r["event_type"] in KINDS]

    def log(self,row,event,actor,reason,old=None,notify=True):
        data=payload(self.branch,row,event,notify)
        AuditRepository(self.conn).append(branch_id=self.branch,actor=actor,action=event,
            table="attendance_alerts",target_id=row["alert_id"],before=old,after=data,reason=reason)
        return data

    def logged_long(self,rid):
        return self.conn.execute("""SELECT 1 FROM attendance_alerts a JOIN employees e USING(employee_id)
            WHERE e.branch_id=? AND a.record_id=? AND a.event_type='LONG_WORKING' LIMIT 1""",
            (self.branch,rid)).fetchone() is not None

    def create(self,key,record,now):
        emp,kind,plan,start=key
        uid=str(uuid4())
        self.conn.execute("""INSERT INTO attendance_alerts(alert_id,employee_id,event_type,
            schedule_id,segment_start,record_id,detected_at) VALUES(?,?,?,?,?,?,?)""",
            (uid,emp,kind,plan,start,record,now))
        row=self.rows(key=uid)[0]
        return self.log(row,kind,AuditActor.system(),"감지 기준 도달")

    def close(self,row,now,event,actor,reason,notify=True):
        status="CANCELLED" if event=="ALERT_CANCELLED" else "RESOLVED"
        at=max(now,row["detected_at"])
        updated=self.conn.execute("""UPDATE attendance_alerts SET status=?,resolved_at=?,revision=revision+1
            WHERE alert_id=? AND revision=? AND status='ACTIVE' AND employee_id IN
            (SELECT employee_id FROM employees WHERE branch_id=?)""",
            (status,at,row["alert_id"],row["revision"],self.branch))
        if updated.rowcount!=1:
            raise ValueError("알림이 변경되었습니다. 다시 조회하세요.")
        new=dict(row,status=status,resolved_at=at,revision=row["revision"]+1)
        return self.log(new,event,actor,reason,payload(self.branch,row,row["event_type"]),notify)
