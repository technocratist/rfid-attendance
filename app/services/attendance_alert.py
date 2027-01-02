"""Local anomaly detection. No changes to punches, work status or payroll."""
from collections import defaultdict,Counter
from contextlib import closing
from dataclasses import asdict,dataclass
from datetime import date,timedelta
import time

from app.database.connection import get_connection
from app.infrastructure.system_clock import local_datetime
from app.models.audit import AuditActor
from app.models.auth import SUPER_ADMIN
from app.repositories.attendance_alert_repository import AttendanceAlertRepository,identity,KINDS
from app.repositories.calendar_query_repository import CalendarQueryRepository
from app.services.calendar_statistics import shift_views
from app.services.schedule_generation_policy import day_epoch
from app.services.next_day_checkin_policy import EARLY
from app.services.attendance_correction_service import AttendanceCorrectionService,AttendanceValidationPolicy
from app.services.attendance_decision import require,audit

MINUTES={"suspect":"지각 의심 (분)","missing":"미출근 (분)","late":"지각 출근 (분)",
         "checkout":"퇴근 누락 (분)","long":"장시간 근무 (분)","interval":"검사 주기 (초)"}
SWITCHES={"check_in":"미출근","late_in":"지각 출근","check_out":"퇴근 누락",
          "overtime":"장시간 근무","notify_in":"미출근 해소 알림","notify_out":"퇴근 누락 해소 알림"}


@dataclass(frozen=True)
class AttendanceAlertSettings:
    suspect:int=1
    missing:int=10
    late:int=10
    checkout:int=30
    long:int=720
    interval:int=30
    check_in:bool=True
    late_in:bool=True
    check_out:bool=True
    overtime:bool=True
    notify_in:bool=True
    notify_out:bool=True

    def __post_init__(self):
        for field,label in MINUTES.items():
            x=getattr(self,field)
            maximum=3600 if field=="interval" else 4320
            require(type(x) is int and 1<=x<=maximum,f"{label} 범위 1~{maximum}")
        require(self.suspect<=min(self.missing,self.late),"지각 의심 기준을 먼저 확인하세요.")
        require(all(type(getattr(self,k)) is bool for k in SWITCHES),"활성화 설정 오류")

    @classmethod
    def read(cls,db):
        return cls(**db.setting("policy",{}))


class AttendanceAlertPolicy:
    def __init__(self,settings,now):
        self.cfg,self.now=settings,now
        self.wanted={}
        self.arrivals={}
        self.departures=set()
        self.suspects=set()
        self.finished={}

    def evaluate(self,emp,segments,records,since):
        cfg,now=self.cfg,self.now
        # One unclosed session spanning adjacent duties has a single final checkout.
        endings={}
        for start,end,plan,day in sorted(segments):
            matches=[]
            for r in records:
                rid=r["record_id"]
                if r["check_in_at"]>=end or (r["check_out_at"] or now+1)<=start:
                    continue
                if r["check_out_at"] is None:
                    if rid in endings and endings[rid][1]!=start:
                        continue
                    if rid not in endings and r["work_date"]<day and r["check_in_at"]<start-EARLY:
                        continue
                matches.append(r)
            key=(emp,"MISSING_CHECK_IN",plan,start)
            if not matches:
                if cfg.check_in and start+cfg.suspect*60<=now<start+cfg.missing*60:
                    self.suspects.add(emp)
                if cfg.check_in and now>=start+cfg.missing*60:
                    self.wanted[key]=None
                continue
            r=min(matches,key=lambda x:x["check_in_at"])
            self.arrivals[key]=r["check_in_at"]
            if cfg.late_in and r["check_in_at"]>=start+cfg.late*60:
                self.wanted[emp,"LATE_CHECK_IN",plan,start]=r["record_id"]
            for r in matches:
                if r["check_out_at"] is None:
                    endings[r["record_id"]]=(start,end,plan)
        for r in records:
            rid=r["record_id"]
            if r["check_out_at"] is not None:
                self.departures.add(rid)
                if (cfg.overtime and since<=r["check_out_at"]<=now and
                        r["check_out_at"]-r["check_in_at"]>=cfg.long*60):
                    self.finished[emp,"LONG_WORKING",None,r["check_in_at"]]=rid
                continue
            if rid in endings:
                start,end,plan=endings[rid]
                if cfg.check_out and now>=end+cfg.checkout*60:
                    self.wanted[emp,"MISSING_CHECK_OUT",plan,start]=rid
            if cfg.overtime and now>=r["check_in_at"]+cfg.long*60:
                self.wanted[emp,"LONG_WORKING",None,r["check_in_at"]]=rid

    def reconcile(self,db,live,previous):
        actor=AuditActor.system()
        emitted=[]
        for key,row in live.items():
            if key in self.wanted and self.wanted[key]==row["record_id"]:
                continue
            event,notify="ALERT_CANCELLED",False
            if key in self.arrivals:
                if self.arrivals[key]>row["detected_at"]:
                    event,notify="CHECK_IN_RESOLVED",self.cfg.notify_in
            elif row["record_id"] in self.departures and row["event_type"] in ("MISSING_CHECK_OUT","LONG_WORKING"):
                event,notify="CHECK_OUT_RESOLVED",self.cfg.notify_out and row["event_type"]=="MISSING_CHECK_OUT"
            emitted.append(db.close(row,self.now,event,actor,"감지 조건 변경",notify))
        # Acknowledged symptoms stay silent until their condition clears.
        for key,rid in self.wanted.items():
            if key not in previous or previous[key]!=rid:
                if key not in live or live[key]["record_id"]!=rid:
                    emitted.append(db.create(key,rid,self.now))
        # A completed long session first seen after checkout is retained as history.
        for key,rid in self.finished.items():
            if key not in live and previous.get(key)!=rid and not db.logged_long(rid):
                opened=db.create(key,rid,self.now)
                emitted.append(opened)
                row=db.rows(key=opened["event_uuid"])[0]
                emitted.append(db.close(row,self.now,"CHECK_OUT_RESOLVED",actor,"퇴근 완료",False))
        return emitted


def scan(db,now):
    c,b=db.conn,db.branch
    cfg=AttendanceAlertSettings.read(db)
    prev=db.setting("state",{})
    if now<prev.get("at",0):
        raise ValueError("시각 역행 · 이전 검사 시각 확인 필요")
    live={identity(r):r for r in db.rows(status="ACTIVE")}
    prior={tuple(x[:4]):x[4] for x in prev.get("seen",[])}
    today=local_datetime(now).date()
    # Start with today and overnight carry-over. Catch up at most seven days after downtime.
    since=max(day_epoch(today-timedelta(days=7)),min(prev.get("at",day_epoch(today)),day_epoch(today)))
    open_starts=[r[0] for r in c.execute("""SELECT check_in_at FROM attendance_records
        WHERE branch_id=? AND check_out_at IS NULL AND status<>'VOID'""",(b,))]
    oldest=min(open_starts,default=None)
    first=local_datetime(min([since,oldest or since]+[k[3] for k in (*live,*prior)])).date()-timedelta(days=1)
    a,z=first.isoformat(),(today+timedelta(days=1)).isoformat()
    staff={r[0]:r[1:] for r in c.execute("""SELECT employee_id,hired_on,resigned_on FROM employees
        WHERE branch_id=? AND deleted_at IS NULL AND status='ACTIVE'""",(b,))}
    q=CalendarQueryRepository(c)
    # Fetch disjoint historical windows for long-lived alerts, not every month
    # between a forgotten checkout and today.
    recent=local_datetime(since).date()-timedelta(days=1)
    days={local_datetime(x).date() for x in open_starts+[k[3] for k in (*live,*prior)]}
    windows=[]
    for day in sorted(days|{recent}):
        begin=max(date(1970,1,1),day-timedelta(days=1))
        finish=today+timedelta(days=1) if day>=recent else day+timedelta(days=1)
        if windows and begin<=windows[-1][1]+timedelta(days=1):
            windows[-1]=(windows[-1][0],max(finish,windows[-1][1]))
        else:
            windows.append((begin,finish))
    rows=[r for x,y in windows for r in q.schedules.calendar_rows(b,staff,x.isoformat(),y.isoformat())]
    plans=shift_views(rows,q.active_links(b,tuple(x.schedule_id for x in rows)))
    excluded={(r[0],r[1]) for r in c.execute("""SELECT employee_id,work_date FROM work_day_status
        WHERE work_date BETWEEN ? AND ? AND (day_type IN ('OFF','WEEKLY_REST','HOLIDAY')
        OR attendance_status IN ('ABSENT','APPROVED_LEAVE','PAID_LEAVE','NOT_REQUIRED'))""",(a,z))}
    ranges=defaultdict(list)
    for e,x,y in c.execute("""SELECT employee_id,start_date,end_date FROM employee_leaves
        WHERE status='APPROVED' AND start_date<=? AND end_date>=?
        UNION ALL SELECT employee_id,first_day,last_day FROM v_attendance_locks
        WHERE first_day<=? AND last_day>=?""",(z,a,z,a)):
        ranges[e].append((x,y))
    def locked(e,d):
        return any(x<=d<=y for x,y in ranges[e])
    watched={(k[0],k[2],k[3]) for k in (*live,*prior)}
    segments,records=defaultdict(list),defaultdict(list)
    for p in plans:
        e,d=p.employee_id,p.work_date
        hired,left=staff[e]
        if d<hired or (left and d>left) or (e,d) in excluded or locked(e,d):
            continue
        for s in p.segments:
            if s.end_at>since or (e,p.schedule_id,s.start_at) in watched or (oldest and s.end_at>oldest):
                segments[e].append((s.start_at,s.end_at,p.schedule_id,d))
    history={}
    for x,y in windows:
        for r in c.execute("""SELECT employee_id,record_id,check_in_at,check_out_at,work_date
            FROM attendance_records WHERE branch_id=? AND status<>'VOID' AND check_in_at<=?
            AND (check_out_at IS NULL OR check_out_at>=?) ORDER BY check_in_at""",
            (b,min(now,day_epoch(y)+172800),day_epoch(x))):
            if r[0] in staff and not locked(r[0],r["work_date"]):
                history[r["record_id"]]=r
    for r in history.values():
        records[r[0]].append(r)
    policy=AttendanceAlertPolicy(cfg,now)
    for e in staff:
        open_days={r["work_date"] for r in records[e] if r["check_out_at"] is None}
        current=[(x,y,k,d) for x,y,k,d in segments[e] if y>since or (e,k,x) in watched or
                 (d in open_days and any(r["check_out_at"] is None and r["work_date"]==d
                                         and r["check_in_at"]<y for r in records[e]))]
        policy.evaluate(e,current,records[e],since)
    events=policy.reconcile(db,live,prior)
    db.put("state",dict(at=now,suspects=len(policy.suspects),
                        seen=[[*k,r] for k,r in policy.wanted.items()]))
    return cfg.interval,events


def inspect_branch(path,branch_code,now=None):
    with closing(get_connection(path)) as c:
        c.execute("BEGIN IMMEDIATE")
        try:
            branch=c.execute("SELECT branch_id FROM branches WHERE branch_code=? AND timezone='Asia/Seoul'",
                             (branch_code,)).fetchone()
            if not branch or c.execute("PRAGMA user_version").fetchone()[0] not in (11, 12):
                raise ValueError("v11~v12 DB 및 지점 코드 확인 필요")
            result=scan(AttendanceAlertRepository(c,branch[0]),int(time.time() if now is None else now))
            c.commit()
            return result
        except BaseException:
            c.rollback()
            raise


class AttendanceAlertService(AttendanceCorrectionService):
    def search(self,first="",last="",keyword="",site=None,kind="",status=""):
        start=day_epoch(date.fromisoformat(first)) if first else None
        end=day_epoch(date.fromisoformat(last))+86400 if last else None
        require(start is None or end is None or start<end,"조회 기간을 확인하세요.")
        with self._scope() as (repo,s):
            db=AttendanceAlertRepository(repo.conn,s.branch_id)
            return db.rows(start,end,keyword.strip(),site,kind,status),db.setting("state",{}).get("at")

    def summary(self):
        with self._scope() as (repo,s):
            db=AttendanceAlertRepository(repo.conn,s.branch_id)
            live=db.rows(status="ACTIVE")
            state=db.setting("state",{})
            cfg=AttendanceAlertSettings.read(db)
            return Counter(r["event_type"] for r in live),live[:3],state.get("at"),state.get("suspects",0),cfg.interval

    def acknowledge(self,key,revision,reason):
        reason=AttendanceValidationPolicy.reason(reason)
        with self._scope(True) as (repo,s):
            db=AttendanceAlertRepository(repo.conn,s.branch_id)
            rows=db.rows(key=key,status="ACTIVE")
            require(rows and rows[0]["revision"]==revision,"이미 처리되었거나 변경된 알림입니다.")
            return db.close(rows[0],int(self.now()),"ALERT_ACKNOWLEDGED",AuditActor.admin(s.admin_id),reason,False)

    def settings(self):
        with self._scope() as (repo,s):
            return AttendanceAlertSettings.read(AttendanceAlertRepository(repo.conn,s.branch_id)),s.role==SUPER_ADMIN

    def configure(self,old,new,reason):
        reason=AttendanceValidationPolicy.reason(reason)
        require(type(new) is AttendanceAlertSettings,"정책 확인 필요")
        with self._scope(True) as (repo,s):
            require(s.role==SUPER_ADMIN,"최고 관리자 권한이 필요합니다.")
            db=AttendanceAlertRepository(repo.conn,s.branch_id)
            require(AttendanceAlertSettings.read(db)==old,"정책 변경 감지 · 다시 조회하세요.")
            from app.services.attendance_tolerance import read_policy
            read_policy(repo.conn,s.branch_id).check(new)
            db.put("policy",asdict(new))
            audit(repo,s,"attendance_alert_settings",s.branch_id,asdict(old),asdict(new),reason)
