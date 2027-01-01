"""STEP 23.13–16. Day decisions are reviewed drafts, not confirmations."""
from dataclasses import dataclass,asdict
import json
from datetime import date,timedelta
from app.infrastructure.system_clock import local_datetime
from app.models.audit import AuditActor
from app.repositories.attendance_decision import Leave,LeaveRepository,WorkAllocationRepository,Portion
from app.repositories.attendance_correction_repository import AttendanceReviewRepository
from app.repositories.calendar_query_repository import CalendarQueryRepository
from app.services.calendar_statistics import shift_views
from app.services.audit_service import AuditService
from app.services.attendance_correction_service import (
    AttendanceCorrectionService,AttendanceValidationPolicy as Validation,AttendanceLockPolicy,
    CorrectionError,CorrectionConflict)

LEAVES={"PAID_LEAVE":"유급휴가","UNPAID":"무급휴가","APPROVED_ABSENCE":"승인 결근","OTHER":"기타 휴가"}
STATES={"PENDING":"판정 대기","WORKED":"근무 완료","ABSENT":"결근","APPROVED_LEAVE":"승인 휴가·결근",
        "PAID_LEAVE":"유급휴가","NOT_REQUIRED":"출근 의무 없음","REVIEW":"검토 필요"}


def require(ok,message):
    if not ok:
        raise CorrectionError(message)


def check(repo,emp,first,last):
    try:
        a,b=date.fromisoformat(first),date.fromisoformat(last)
    except (ValueError,TypeError):
        raise CorrectionError("날짜를 확인하세요.") from None
    require(date(1970,1,1)<=a<=b<=date(9998,12,31) and a.isoformat()==first and b.isoformat()==last,
            "시작일과 종료일을 확인하세요.")
    require(repo.conn.execute("""SELECT 1 FROM employees WHERE employee_id=? AND branch_id=?
        AND deleted_at IS NULL AND hired_on<=? AND (resigned_on IS NULL OR resigned_on>=?)""",
        (emp,repo.branch,first,last)).fetchone(),"직원의 지점 및 재직 기간을 확인하세요.")
    return a,b


def shifts(repo,emp,a,b):
    # The repository is scoped to one authorized SQLite transaction. Reuse schema
    # checks only, never cache mutable schedules across reads.
    q=getattr(repo,"calendar_reader",None)
    if q is None:
        q=repo.calendar_reader=CalendarQueryRepository(repo.conn)
    rows=q.schedules.calendar_rows(repo.branch,[emp],a.isoformat(),b.isoformat())
    links=q.active_links(repo.branch,tuple(r.schedule_id for r in rows))
    return tuple(sorted((p for p in shift_views(rows,links) if p.segments),key=lambda p:p.start_at))


def audit(repo,s,table,key,old,new,reason,action="UPDATE"):
    service=AuditService(repo.conn,s.branch_id,AuditActor.admin(s.admin_id))
    service.repo.append(branch_id=s.branch_id,actor=service.actor,action=action,
        table=table,target_id=key,before=old,after=new,reason=reason)


def invalidate(repo,s,emp,first,last):
    days=AttendanceReviewRepository(repo.conn,repo.branch)
    for old in days.search(first,last,employee=emp):
        if old["attendance_status"]=="PENDING":
            continue
        AttendanceLockPolicy.check(repo.conn,emp,old["work_date"],old["work_date"],None)
        with AuditService(repo.conn,repo.branch,AuditActor.admin(s.admin_id)).track(
                "work_day_status",old["day_status_id"],"UPDATE","근태 근거 변경 · 재판정 필요"):
            repo.conn.execute("""UPDATE work_day_status SET attendance_status='PENDING',
                counts_as_attended=NULL,late_seconds=NULL,early_leave_seconds=NULL,leave_type=NULL,
                reviewed_by=NULL,reviewed_at=NULL,reason=NULL,updated_at=unixepoch(),revision=revision+1
                WHERE day_status_id=?""",(old["day_status_id"],))


class LeaveService(AttendanceCorrectionService):
    def list_for(self,emp):
        with self._scope() as (repo,_):
            require(repo.conn.execute("SELECT 1 FROM employees WHERE branch_id=? AND employee_id=? AND deleted_at IS NULL",
                (repo.branch,emp)).fetchone(),"직원을 확인하세요.")
            return LeaveRepository(repo.conn,emp).rows()

    def preview(self,emp,first,last):
        with self._scope() as (repo,_):
            a,b=check(repo,emp,first,last)
            return shifts(repo,emp,a,b)

    def save(self,emp,first,last,kind,status,counts,reason,old=None):
        reason=Validation.reason(reason)
        require(kind in LEAVES and status in ("PENDING","APPROVED","CANCELLED"),"휴가 종류와 승인 상태를 확인하세요.")
        require(counts in (0,1,None) and (status!="APPROVED" or counts is not None),"출근 인정 여부를 선택하세요.")
        with self._scope(True) as (repo,s):
            db=LeaveRepository(repo.conn,emp)
            check(repo,emp,first,last)
            if old:
                if old not in db.rows() or old.status=="CANCELLED":
                    raise CorrectionConflict("휴가 정보가 변경되었습니다. 다시 조회하세요.")
                if status=="CANCELLED":
                    first,last,kind,counts=old.first,old.last,old.kind,old.counts
            else:
                require(status!="CANCELLED","기존 휴가를 선택하세요.")
            if status!="CANCELLED":
                require(not any(x!=old and x.status!="CANCELLED" for x in db.rows(first,last)),
                        "같은 기간에 이미 신청 또는 승인된 휴가가 있습니다.")
            for x,y in {(first,last),(old.first,old.last) if old else (first,last)}:
                AttendanceLockPolicy.check(repo.conn,emp,x,y,None)
                if status=="APPROVED" or (old and old.status=="APPROVED"):
                    invalidate(repo,s,emp,x,y)
            new=db.write(old,first,last,kind,status,counts,reason,s.admin_id)
            if status=="APPROVED":
                from app.repositories.attendance_alert_repository import AttendanceAlertRepository,identity
                alerts=AttendanceAlertRepository(repo.conn,s.branch_id)
                cancelled=set()
                for row in alerts.rows(status="ACTIVE"):
                    if row["employee_id"]==emp and first<=row["work_date"]<=last and row["event_type"] in ("MISSING_CHECK_IN","LATE_CHECK_IN"):
                        alerts.close(row,int(self.now()),"ALERT_CANCELLED",AuditActor.admin(s.admin_id),"휴가 승인",False)
                        cancelled.add(identity(row))
                if cancelled:
                    state=alerts.setting("state",{})
                    state["seen"]=[x for x in state.get("seen",[]) if tuple(x[:4]) not in cancelled]
                    alerts.put("state",state)
                repo.conn.execute("""UPDATE attendance_alerts SET status='CANCELLED',resolved_at=unixepoch(),
                    revision=revision+1 WHERE employee_id=? AND status='ACTIVE'
                    AND event_type IN ('MISSING_CHECK_IN','NO_CHECK_IN','LATE','LATE_CHECK_IN','LATE_SUSPECTED')
                    AND coalesce((SELECT work_date FROM work_schedules WHERE schedule_id=attendance_alerts.schedule_id),
                    date(segment_start,'unixepoch','+9 hours')) BETWEEN ? AND ?""",(emp,first,last))
            audit(repo,s,"employee_leaves",new.key,asdict(old) if old else None,asdict(new),
                  "휴가 상태 변경" if old else "휴가 등록","UPDATE" if old else "CREATE")
            return new


def split_rest(record,a,b):
    return sum(max(0,min(b,x.end_at)-max(a,x.start_at)) for x in record.breaks if x.start_at is not None)


@dataclass(frozen=True)
class Distribution:
    record:object
    plans:tuple
    saved:tuple
    stale:bool=False

    def validate(self,parts):
        r=self.record
        require(r.worked_seconds is not None,"퇴근 및 실제 휴게시간을 먼저 확인하세요.")
        cursor=r.check_in_at
        plans={x.schedule_id:x for x in self.plans}
        timed=all(x.start_at is not None for x in r.breaks)
        require(parts,"배분할 구간을 추가하세요.")
        for x in parts:
            p=plans.get(x.schedule)
            require(p and p.kind==x.kind,"일정 또는 근무 유형이 변경되었습니다.")
            require(all(type(v) is int for v in (x.start,x.end,x.rest)) and
                    cursor==x.start<x.end<=r.check_out_at and 0<=x.rest<=x.end-x.start,
                    "출근부터 퇴근까지 공백·중복 없이 연속 구간으로 배분하세요.")
            require(any(z.start_at<x.end and x.start<z.end_at for z in p.segments),
                    "해당 시간에 유효한 일정이 없습니다.")
            require(not any(z.start_at<x.end and x.start<z.end_at for other in self.plans
                            if other!=p for z in other.segments),"다른 일정의 근무 구간을 포함합니다.")
            if p.kind!="SUBSTITUTE" and p.substitution_ids:
                covered=sum(max(0,min(x.end,z.end_at)-max(x.start,z.start_at)) for z in p.segments)
                require(covered==min(x.end,p.end_at)-max(x.start,p.start_at),
                        "대타에게 넘긴 구간은 원래 근무자에게 배분할 수 없습니다.")
            minimum=split_rest(r,x.start,x.end)
            require(x.rest>=minimum and (not timed or x.rest==minimum),"등록된 실제 휴게 구간과 다릅니다.")
            cursor=x.end
        require(cursor==r.check_out_at and sum(x.net for x in parts)==r.worked_seconds,
                "실제 체류·휴게·순근무 합계와 배분 합계가 일치해야 합니다.")

    def suggest(self):
        r=self.record
        if self.saved:
            return tuple(x for _,x in self.saved)
        if not r.check_out_at:
            return ()
        result=[]
        for p in self.plans:
            for z in p.segments:
                a,b=max(z.start_at,r.check_in_at),min(z.end_at,r.check_out_at)
                if a<b:
                    result.append(Portion(p.schedule_id,a,b,split_rest(r,a,b),p.kind))
        result.sort(key=lambda x:x.start)
        if len(result)==1:
            p=result[0]
            return (Portion(p.schedule,r.check_in_at,r.check_out_at,
                            sum(b.duration_seconds for b in r.breaks),p.kind),)
        return tuple(result)


def distribution(repo,key):
    r=repo.get(key)
    require(r and r.status=="COMPLETED" and r.check_out_at is not None,"완료된 근무 기록을 선택하세요.")
    a,_=check(repo,r.employee_id,r.work_date,r.work_date)
    b=local_datetime(r.check_out_at-1).date()
    plans=tuple(p for p in shifts(repo,r.employee_id,a-timedelta(days=1),b)
                if any(z.start_at<r.check_out_at and z.end_at>r.check_in_at for z in p.segments))
    rows=WorkAllocationRepository(repo.conn,key).rows()
    stale=False
    if rows:
        log=repo.conn.execute("""SELECT after_json FROM audit_logs WHERE branch_id=?
            AND target_table='attendance_allocations' AND target_id=? ORDER BY rowid DESC LIMIT 1""",
            (repo.branch,key)).fetchone()
        evidence=json.loads(log[0]) if log and log[0] else {}
        stale=(evidence.get("schedule_versions")!={p.schedule_id:p.revision for p in plans}
               or evidence.get("record_revision")!=r.revision)
    return Distribution(r,plans,rows,stale)


class WorkAllocationService(AttendanceCorrectionService):
    def load(self,key):
        with self._scope() as (repo,_):
            return distribution(repo,key)

    def save(self,expected,parts,reason,*,release=False):
        reason=Validation.reason(reason)
        with self._scope(True) as (repo,s):
            return self._store_parts(repo,s,expected,parts,reason,release)

    def _store_parts(self,repo,s,expected,parts,reason,release):
        current=distribution(repo,expected.record.record_id)
        if current!=expected:
            raise CorrectionConflict("기록·휴게·일정 또는 배분이 변경되었습니다. 다시 조회하세요.")
        r=current.record
        last=local_datetime(r.check_out_at-1).date().isoformat()
        require(r.confirmed_at is None,"확정 기록입니다.")
        AttendanceLockPolicy.check(repo.conn,r.employee_id,r.work_date,last,None)
        parts=tuple(parts)
        if release:
            require(current.saved and not parts,"해제할 기존 배분을 확인하세요.")
        else:
            current.validate(parts)
        for day in {p.work_date for p in current.plans}|{r.work_date}:
            AttendanceLockPolicy.check(repo.conn,r.employee_id,day,day,None)
            invalidate(repo,s,r.employee_id,day,day)
        db=WorkAllocationRepository(repo.conn,r.record_id)
        db.replace(parts,s.admin_id)
        def snap(rows):
            return dict(employee_id=r.employee_id,record_revision=r.revision,
                        schedule_versions={p.schedule_id:p.revision for p in current.plans},
                        allocations=[dict(id=k,**asdict(p)) for k,p in rows])
        audit(repo,s,"attendance_allocations",r.record_id,snap(current.saved),snap(db.rows()),reason)


@dataclass(frozen=True)
class Day:
    employee:str
    day:str
    plans:tuple
    records:tuple
    leave:Leave | None
    saved:dict | None
    allocations:tuple
    late:int
    early:int
    proposal:str
    issues:tuple


class AttendanceJudgmentPolicy:
    @staticmethod
    def measure(plans,intervals):
        late=early=0
        missing=False
        for p in plans:
            for z in p.segments:
                hit=[(a,b) for a,b in intervals if a<z.end_at and b>z.start_at]
                if not hit:
                    missing=True
                else:
                    late+=max(0,min(x[0] for x in hit)-z.start_at)
                    early+=max(0,z.end_at-max(x[1] for x in hit))
        return late,early,missing


class AttendanceJudgmentService(AttendanceCorrectionService):
    def _day(self,repo,emp,day):
        a,_=check(repo,emp,day,day)
        plans=shifts(repo,emp,a,a)
        leave=next((x for x in LeaveRepository(repo.conn,emp).rows(day,day) if x.status=="APPROVED"),None)
        rows=AttendanceReviewRepository(repo.conn,repo.branch).search(day,day,employee=emp)
        saved=rows[0] if rows else None
        records=tuple(repo.get(x[0]) for x in repo.conn.execute("""SELECT record_id FROM attendance_records
            WHERE employee_id=? AND branch_id=? AND work_date=? AND status<>'VOID' ORDER BY check_in_at""",
            (emp,repo.branch,day)))
        intervals=[]
        issues=[]
        allocations=[]
        now=int(self.now())
        for r in records:
            if r.status!="COMPLETED" or r.check_out_at is None:
                issues.append("미퇴근·검토 기록")
                continue
            intervals.append((r.check_in_at,r.check_out_at))
            d=distribution(repo,r.record_id)
            allocations.append(d)
            try:
                require(not d.stale,"일정 변경 · 실적 재배분 필요")
                d.validate(tuple(x for _,x in d.saved))
            except CorrectionError as exc:
                issues.append(str(exc))
        late,early,missing=AttendanceJudgmentPolicy.measure(plans,intervals)
        if any(z.end_at>now for p in plans for z in p.segments):
            issues.append("일정 종료 전")
        if leave and records:
            issues.append("승인 휴가일 근무 확인")
        if leave and not records:
            proposal="PAID_LEAVE" if leave.kind=="PAID_LEAVE" else "APPROVED_LEAVE"
        elif records:
            if missing:
                issues.append("일부 일정 출근 누락")
            proposal="REVIEW" if issues else "WORKED"
        elif not plans:
            proposal="NOT_REQUIRED"
        elif issues:
            proposal="PENDING"
        else:
            proposal="REVIEW"
            issues.append("결근 의심 · 태그 누락 확인")
        return Day(emp,day,plans,records,leave,saved,tuple(allocations),late,early,proposal,tuple(issues))

    def load(self,emp,day):
        with self._scope() as (repo,_):
            return self._day(repo,emp,day)

    def save(self,expected,status,counts,late,early,reason):
        reason=Validation.reason(reason)
        with self._scope(True) as (repo,s):
            return self._store_day(repo,s,expected,status,counts,late,early,reason)

    def _store_day(self,repo,s,expected,status,counts,late,early,reason):
        emp,day=expected.employee,expected.day
        d=self._day(repo,emp,day)
        if expected!=d:
            raise CorrectionConflict("근태 근거가 변경되었습니다. 다시 조회하세요.")
        AttendanceLockPolicy.check(repo.conn,emp,day,day,None)
        require(status in STATES and day<=local_datetime(int(self.now())).date().isoformat(),"판정일 또는 상태를 확인하세요.")
        require(all(type(v) is int and 0<=v<=86400 for v in (late,early)),"인정 시간은 0~24시간입니다.")
        if status in ("PENDING","REVIEW"):
            counts=None
        else:
            require(counts in (0,1),"출근 인정 여부를 선택하세요.")
        if status=="WORKED":
            require(d.records and all(r.worked_seconds is not None and r.confirmed_at is None for r in d.records),
                    "완료된 기록과 실제 휴게를 확인하세요.")
            for dist in d.allocations:
                require(not dist.stale,"일정 변경 · 실적 재배분 필요")
                dist.validate(tuple(x for _,x in dist.saved))
            require("일정 종료 전" not in d.issues,"일정 종료 후 판정하세요.")
        elif status=="ABSENT":
            require(not d.records and not d.leave and d.plans and not counts and "일정 종료 전" not in d.issues,
                    "근무 기록·승인 휴가·예정 일정과 출근 인정 여부를 확인하세요.")
        elif status=="NOT_REQUIRED":
            require(not d.plans and not d.records and not d.leave,"근무 의무 또는 실적이 있습니다.")
        elif status in ("APPROVED_LEAVE","PAID_LEAVE"):
            require(d.leave and d.proposal==status and counts==d.leave.counts,"승인 휴가 및 출근 인정 정보를 확인하세요.")
        require(status in ("WORKED","REVIEW") or not (late or early),"해당 판정에 지각·조퇴 시간을 입력할 수 없습니다.")
        days=AttendanceReviewRepository(repo.conn,repo.branch)
        old=d.saved
        dtype=old["day_type"] if old else ("CONTRACTED" if any(p.kind=="NORMAL" for p in d.plans)
              else "EXTRA" if d.records or d.plans else "OFF")
        require(days.save(emp,day,dtype,status,revision=old["revision"] if old else None,
            counts=counts,late=late,early=early,leave=d.leave.kind if d.leave else None)==1,"저장 충돌")
        repo.conn.execute("""UPDATE work_day_status SET reason=?,reviewed_at=unixepoch(),reviewed_by=?
            WHERE employee_id=? AND work_date=?""",(reason,s.admin_id,emp,day))
        new=days.search(day,day,employee=emp)[0]
        def public(row):
            return {k:v for k,v in row.items() if k!="reason"} if row else None
        audit(repo,s,"work_day_status",new["day_status_id"],public(old),
              dict(public(new),observed_late_seconds=d.late,observed_early_seconds=d.early),
              reason,"UPDATE" if old else "CREATE")
