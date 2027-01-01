"""Reconcile generated schedules without rewriting manual or historical records.

Trusted internal policy: caller owns authorization, transaction and contract
write. The plan is built against the prospective contract state BEFORE any
mutation, and cancellation occurs before a term is shortened.
"""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4
from app.infrastructure.system_clock import today_kst,capture_clock
from app.models.schedule_plan import ScheduleChange,SchedulePlan,ScheduleApplyResult
from app.models.work_schedule import WorkScheduleConflict,WorkScheduleValidationError
from app.models.employment_term import EmploymentTerm
from app.models.audit import AuditActor
from app.repositories.work_schedule_repository import WorkScheduleRepository
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.audit_service import AuditService
from app.services.schedule_generation_policy import (
    MAX_RANGE_DAYS,MIN_DATE,MAX_DATE,parse_day,date_range,expand,schedule_on,valid_term,intersects,
)
from app.services.schedule_lock_policy import ScheduleLockPolicy

def prospective_term(term_id,employee_id,data):
    return EmploymentTerm(term_id=term_id,employee_id=employee_id,created_at=0,
                          **vars(data))

def all_terms(repo,branch,employee_id):
    result=[]
    for offset in range(0,2**31-1,500):
        page=repo.history(branch,employee_id,limit=500,offset=offset)
        result.extend(page.items)
        if len(result)>=page.total:
            return tuple(result)

def all_active(repo,branch,employee_id):
    result=[]
    for offset in range(0,2**31-1,500):
        page=repo.search(branch,employee_id=employee_id,status="PLANNED",limit=500,offset=offset)
        result.extend(page.items)
        if len(result)>=page.total:
            return tuple(result)

def equivalent_manual(old,new):
    """A matching existing normal shift satisfies the plan, without adoption."""
    if old.schedule_kind!="CONTRACTED":
        return False
    # A manually entered duration-only break cannot prove the interval.
    return all(getattr(old,k)==getattr(new,k) for k in (
        "work_date","start_at","end_at","planned_break_seconds","contracted_seconds",
        "break_start_at","break_end_at"))

def same_generated(old,new):
    # Preserve manual notes in the rare event an existing generated row has one.
    return old.as_input()==replace(new,note=old.note)

class ScheduleSyncPolicy:
    def __init__(self,conn,session):
        self.conn=conn
        self.session=session
        self.branch=session.branch_id
        self.repo=WorkScheduleRepository(conn)
        self.terms=EmploymentTermRepository(conn)
        self.audit=AuditService(conn,self.branch,AuditActor.admin(session.admin_id))
        self.today=today_kst()
        self.as_of=capture_clock()[0]

    def _automatic_window(self,term,employee):
        # One rolling year from today or a future start; explicit extension
        # handles long/open-ended contracts. Already generated dates outside
        # this window are also reconciled when a term changes.
        if term.effective_to is not None and term.effective_to<=self.today.isoformat():
            return None
        start=max(self.today,parse_day(max(term.effective_from,MIN_DATE.isoformat())),
                  parse_day(max(employee.hired_on,MIN_DATE.isoformat())))
        end=min(MAX_DATE,start+timedelta(days=MAX_RANGE_DAYS-1))
        if term.effective_to is not None:
            end=min(end,parse_day(term.effective_to)-timedelta(days=1))
        if employee.resigned_on is not None:
            end=min(end,parse_day(max(employee.resigned_on,MIN_DATE.isoformat())))
        return None if end<start else (start.isoformat(),end.isoformat())

    def _neighbor_check(self,terms,employee,affected_ids):
        # A cross-contract overnight boundary is a conflict even if the
        # neighbouring contract has not yet been materialized.
        ordered=sorted(terms,key=lambda t:t.effective_from)
        for a,b in zip(ordered,ordered[1:]):
            if not ({a.term_id,b.term_id}&affected_ids):
                continue
            if a.effective_to is None or a.effective_to>b.effective_from:
                raise WorkScheduleConflict("중복 적용되는 근로계약이 있습니다.")
            if a.effective_to!=b.effective_from:
                continue
            day=parse_day(max(b.effective_from,MIN_DATE.isoformat()))
            if day==MIN_DATE:
                continue
            x=schedule_on(a,employee,day-timedelta(days=1))
            y=schedule_on(b,employee,day)
            if x and y and intersects(x,y):
                raise WorkScheduleConflict("계약 변경 경계의 익일 근무와 다음 근무가 겹칩니다.")

    def plan(self,employee,*,replacements=None,start_date=None,end_date=None):
        original=all_terms(self.terms,self.branch,employee.employee_id)
        active=all_active(self.repo,self.branch,employee.employee_id)
        if replacements is None:
            if start_date is None or end_date is None:
                raise WorkScheduleValidationError("조회 시작일·종료일을 지정하세요.")
            date_range(start_date,end_date)
            terms=original
            affected={t.term_id for t in original}
            managed=tuple(s for s in active if s.source=="GENERATED"
                          and start_date<=s.work_date<=end_date)
        else:
            after={t.term_id:t for t in original}
            after.update(replacements)
            terms=tuple(after.values())
            affected=set(replacements)
            managed=tuple(s for s in active if s.source=="GENERATED" and s.term_id in affected)
        selected={t.term_id:t for t in terms if t.term_id in affected}
        for t in selected.values():
            valid_term(t)
        self._neighbor_check(terms,employee,affected)
        desired={}
        for t in selected.values():
            window=((start_date,end_date) if replacements is None else self._automatic_window(t,employee))
            if window:
                for data in expand(t,employee,*window):
                    key=(t.term_id,data.work_date)
                    desired[key]=data
        # Never create missing historical schedules during automatic sync,
        # but check every existing generated schedule against the changed term,
        # even outside the current rolling horizon.
        if replacements is not None:
            for s in managed:
                for t in selected.values():
                    new=schedule_on(t,employee,parse_day(s.work_date))
                    if new:
                        desired[(t.term_id,s.work_date)]=new
        plan=self._reconcile(employee,original,active,managed,desired,start_date,end_date)
        if replacements is not None:
            # A legacy/manual row may explicitly reference a contract; the
            # v9 FK/guard disallows shortening that contract past its day.
            for row in active:
                term=selected.get(row.term_id)
                if row.source!="GENERATED" and term and (row.work_date<term.effective_from or
                        (term.effective_to is not None and row.work_date>=term.effective_to)):
                    plan=replace(plan,changes=plan.changes+(ScheduleChange(
                        "BLOCKED",row.work_date,row,None,("MANUAL_REVIEW_REQUIRED",)),))
        return plan

    def retirement_plan(self,employee,*,hired_on,resigned_on,deleting=False):
        original=all_terms(self.terms,self.branch,employee.employee_id)
        active=all_active(self.repo,self.branch,employee.employee_id)
        def out(s):
            return (s.work_date<hired_on or
                    (resigned_on is not None and s.work_date>resigned_on) or
                    (deleting and s.work_date>=self.today.isoformat()))
        managed=tuple(s for s in active if s.source=="GENERATED" and out(s))
        plan=self._reconcile(employee,original,active,managed,{},None,None)
        rows=tuple(ScheduleChange("BLOCKED",s.work_date,s,None,("MANUAL_REVIEW_REQUIRED",))
                   for s in active if s.source!="GENERATED" and out(s))
        return replace(plan,changes=plan.changes+rows)

    def _reconcile(self,employee,terms,active,managed,desired,start,end):
        locks=ScheduleLockPolicy(self.conn,self.branch,employee.employee_id,today=self.today,as_of=self.as_of)
        changes=[]
        seen=set()
        for s in managed:
            key=(s.term_id,s.work_date)
            if key in seen:
                # Corrupt ambiguous generated rows must not be chosen silently.
                changes.append(ScheduleChange("BLOCKED",s.work_date,s,None,("AMBIGUOUS_GENERATED",)))
                continue
            seen.add(key)
            new=desired.pop(key,None)
            if new is not None and same_generated(s,new):
                reasons=locks.reasons(s,existing=s)
                changes.append(ScheduleChange("PROTECTED" if reasons else "KEEP",s.work_date,s,new,reasons))
                continue
            reasons=locks.reasons(s,existing=s)
            if new is not None:
                new=replace(new,note=s.note)
                reasons=tuple(dict.fromkeys(reasons+locks.reasons(new)))
            changes.append(ScheduleChange("BLOCKED" if reasons else ("CHANGE" if new else "CANCEL"),
                                           s.work_date,s,new,reasons))
        # Explicit, contract-bound manual rows include cancellations. Do not
        # resurrect them during batch generation. Unbound legacy entries retain
        # the original match/conflict rules.
        if desired:
            days = [d for _, d in desired]
            bounds = (employee.employee_id, min(days), max(days))
            off = {r[0] for r in self.conn.execute("""SELECT work_date FROM work_day_status
                WHERE employee_id=? AND work_date BETWEEN ? AND ?
                AND day_type IN ('OFF','WEEKLY_REST','HOLIDAY')""", bounds)}
            manual = {r[0] for r in self.conn.execute("""SELECT work_date FROM work_schedules
                WHERE employee_id=? AND work_date BETWEEN ? AND ? AND source='MANUAL'
                AND term_id IS NOT NULL AND schedule_kind='CONTRACTED'""", bounds)}
        for new in desired.values():
            if new.work_date in off or new.work_date in manual:
                why = "DESIGNATED_OFF" if new.work_date in off else "MANUAL_OVERRIDE"
                changes.append(ScheduleChange("PROTECTED",new.work_date,None,new,(why,)))
                continue
            matched=[s for s in active if s.source!="GENERATED" and equivalent_manual(s,new)]
            if len(matched)==1:
                # Already present; no new write even on a protected day.
                changes.append(ScheduleChange("PROTECTED",new.work_date,matched[0],new,("MANUAL_MATCH",)))
                continue
            reasons=locks.reasons(new)
            changes.append(ScheduleChange("BLOCKED" if reasons else "ADD",new.work_date,None,new,reasons))
        # Only compare with rows that would remain after the cancellation
        # phase. Never delete or overwrite independent manual/legacy shifts.
        removed={c.before.schedule_id for c in changes if c.action in ("CHANGE","CANCEL") and c.before}
        remaining=[s for s in active if s.schedule_id not in removed]
        planned=[]
        checked=[]
        for c in sorted(changes,key=lambda c:(c.work_date,c.after.start_at if c.after else 0,
                                                c.before.schedule_id if c.before else "",c.action)):
            if c.action not in ("ADD","CHANGE"):
                checked.append(c)
                continue
            new=c.after
            matches=[s for s in remaining if s.source!="GENERATED" and equivalent_manual(s,new)]
            conflicts=[s for s in remaining if intersects(s,new) or
                       (s.source!="GENERATED" and s.schedule_kind=="CONTRACTED" and s.work_date==new.work_date)]
            if c.action=="ADD" and len(matches)==1 and conflicts==matches:
                checked.append(ScheduleChange("PROTECTED",new.work_date,matches[0],new,("MANUAL_MATCH",)))
            elif conflicts or any(intersects(s,new) for s in planned):
                checked.append(replace(c,action="BLOCKED",reasons=("INTERVAL_CONFLICT",)))
            else:
                planned.append(new)
                checked.append(c)
        return SchedulePlan(employee.employee_id,start,end,self.today.isoformat(),tuple(checked),
                            (employee,terms,active))

    @staticmethod
    def require_applicable(plan):
        if not plan.can_apply:
            blocked=next(c for c in plan.changes if c.action=="BLOCKED")
            raise WorkScheduleConflict(f"{blocked.work_date}: 보호된 근태 또는 근무 일정 충돌이 있습니다. 일정과 미리보기를 확인하세요. ({', '.join(blocked.reasons)})")

    def cancel_phase(self,plan):
        self.require_applicable(plan)
        ids=[]
        for c in plan.changes:
            if c.action in ("CHANGE","CANCEL"):
                with self.audit.track("work_schedules",c.before.schedule_id,"UPDATE","계약 일정 동기화: 기존 일정 취소"):
                    self.repo.cancel(self.branch,c.before.schedule_id,expected=c.before)
                ids.append(c.before.schedule_id)
        return tuple(ids)

    def create_phase(self,plan,cancelled=()):
        self.require_applicable(plan)
        ids=[]
        for c in plan.changes:
            if c.action in ("CHANGE","ADD"):
                ident=str(uuid4())
                with self.audit.track("work_schedules",ident,"CREATE","계약 일정 동기화: 정상 근무 생성"):
                    self.repo.insert(self.branch,plan.employee_id,ident,c.after)
                ids.append(ident)
        return ScheduleApplyResult(plan,tuple(ids),tuple(cancelled))

    def apply(self,plan):
        return self.create_phase(plan,self.cancel_phase(plan))
