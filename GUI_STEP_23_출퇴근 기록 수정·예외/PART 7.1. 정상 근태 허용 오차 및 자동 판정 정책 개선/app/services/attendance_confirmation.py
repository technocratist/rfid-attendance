"""Day and week locks. Dates are local work dates, week_end is exclusive."""
from dataclasses import dataclass
from uuid import uuid4
from app.services.attendance_correction_service import AttendanceLockPolicy
from datetime import date,timedelta
import json

from app.repositories.weekly_attendance import WeeklyAttendanceRepository
from app.services.attendance_decision import (AttendanceJudgmentService, Validation, check,
    require, audit, Day, CorrectionConflict, local_datetime)
from app.services.schedule_generation_policy import day_epoch

WEEK = "weekly_attendance_confirmations"
DAY = "work_day_status"


@dataclass(frozen=True)
class Row:
    day: str
    detail: Day | None
    term: dict | None
    issues: tuple
    events: tuple
    external: tuple = ()

    @property
    def saved(self):
        return (self.detail.saved if self.detail else None) or {}

    @property
    def confirmed(self):
        return self.saved.get("confirmed_at") is not None

    @property
    def totals(self):
        result = dict(NORMAL=0, SUBSTITUTE=0, EXTRA=0)
        if self.detail:
            for dist in self.detail.allocations:
                for _, part in dist.saved:
                    result[part.kind] += part.net
        return result

    def snapshot(self):
        data = {k:v for k,v in self.saved.items() if k!="reason"}
        data.update(contract=self.term, seconds=self.totals,
                    records=[r.record_id for r in self.detail.records])
        return data


@dataclass(frozen=True)
class Week:
    employee: str
    anchor: str
    rows: tuple
    end: str
    active: dict | None
    issues: tuple
    paid: bool

    @property
    def first(self):
        return self.rows[0].day

    @property
    def summary(self):
        states = [r.saved.get("attendance_status") for r in self.rows if r.term]
        return dict(seconds=sum(sum(r.totals.values()) for r in self.rows if r.term),
            worked=states.count("WORKED"), absent=states.count("ABSENT"),
            leave=states.count("APPROVED_LEAVE")+states.count("PAID_LEAVE"),
            pending=sum(1 for r in self.rows if r.term and not r.confirmed))


class AttendanceConfirmationPolicy:
    @staticmethod
    def blockers(d, today, now):
        saved = d.saved or {}
        status = saved.get("attendance_status")
        absent = status=="ABSENT" and not d.records and not d.leave and d.plans
        if d.day>today or any((r.check_out_at or 0)>now for r in d.records):
            yield "근무 종료 전"
        if not saved.get("reviewed_by") or saved.get("reviewed_at") is None or status in (None,"PENDING","REVIEW") or saved.get("counts_as_attended") is None:
            yield "판정 미완료"
        elif not absent and status!=d.proposal:
            yield "근태 재판정 필요"
        if d.leave and saved.get("counts_as_attended")!=d.leave.counts:
            yield "휴가 인정 여부 확인"
        for issue in d.issues:
            if not (absent and issue=="결근 의심 · 태그 누락 확인"):
                yield issue
        if any(r.worked_seconds is None for r in d.records):
            yield "근무·휴게 미확인"
        elif sum(r.worked_seconds for r in d.records)!=sum(p.net for a in d.allocations for _,p in a.saved):
            yield "실적 합계 불일치"


class AttendanceConfirmationService(AttendanceJudgmentService):
    def _week(self, repo, emp, anchor):
        base,_ = check(repo,emp,anchor,anchor)
        db = WeeklyAttendanceRepository(repo,emp)
        active = db.active(anchor)
        term = db.contract(anchor)
        require(active or term,"계약 기간 안의 기준일을 선택하세요.")
        first = date.fromisoformat(active["week_start"]) if active else base-timedelta(
            days=(base.weekday()-term["week_start_weekday"])%7)
        end = first+timedelta(days=7)
        now = int(self.now())
        today = local_datetime(now).date().isoformat()
        person = db.one("SELECT hired_on,resigned_on FROM employees WHERE employee_id=?")
        rows, issues = [], []
        for i in range(7):
            dt = first+timedelta(days=i)
            day = dt.isoformat()
            employed = person["hired_on"]<=day<=(person["resigned_on"] or "9999-12-31")
            contract = db.contract(day) if employed else None
            d = self._day(repo,emp,day) if employed else None
            errors = list(db.pending(day,day_epoch(dt)))
            events = db.events(day,day_epoch(dt))
            if events:
                errors.append("RFID 이벤트 검토 필요")
            external = list(errors)
            if not contract:
                if db.one("SELECT 1 FROM attendance_records WHERE employee_id=? AND work_date=? AND status<>'VOID'",day) or db.one(
                    "SELECT 1 FROM work_schedules WHERE employee_id=? AND work_date=? AND status='PLANNED'",day) or (d and (d.leave or d.saved)):
                    errors.append("계약 외 근태 확인")
            else:
                if contract["week_start_weekday"]!=first.weekday():
                    errors.append("주 시작 요일 변경 확인")
                errors.extend(AttendanceConfirmationPolicy.blockers(d,today,now))
                if db.paid(day,day):
                    errors.append("급여 마감")
                    external.append("급여 마감")
            row = Row(day,d,contract,tuple(dict.fromkeys(errors)),events,tuple(external))
            rows.append(row)
            if errors or (contract and not row.confirmed):
                issues.append(day)
        if day_epoch(end)>now:
            issues.append("주 종료 전")
        paid = db.paid(rows[0].day,rows[-1].day)
        if paid:
            issues.append("급여 마감")
        return Week(emp,anchor,tuple(rows),end.isoformat(),active,tuple(issues),paid)

    def week(self, employee, anchor):
        with self._scope() as (repo,_):
            return self._week(repo,employee,anchor)

    def monthly(self, year, month):
        first = date(year,month,1)
        end = (first+timedelta(days=32)).replace(day=1)
        with self._scope() as (repo,_):
            return WeeklyAttendanceRepository.monthly(repo,first.isoformat(),end.isoformat())

    def review_event(self, expected, event_id, reason):
        """Explicitly acknowledge a checked exception. Never change the RFID event."""
        reason = Validation.reason(reason)
        with self._scope(True) as (repo,s):
            w = self._week(repo,expected.employee,expected.anchor)
            require(w==expected,"근태가 변경되었습니다. 다시 조회하세요.")
            affected = [r.day for r in w.rows if any(x[0]==event_id for x in r.events)]
            require(affected,"검토 대상 태그를 확인하세요.")
            for day in affected:
                AttendanceLockPolicy.check(repo.conn,w.employee,day,day,None)
            key = str(uuid4())
            repo.conn.execute("""INSERT INTO attendance_event_reviews
                (review_id,event_id,admin_id,resolution,reason) VALUES(?,?,?,'IGNORED',?)""",
                (key,event_id,s.admin_id,reason))
            audit(repo,s,"attendance_event_reviews",key,None,dict(event_id=event_id,
                resolution="IGNORED",employee_id=w.employee),reason,"REVIEW")

    def apply(self, expected, action, reason, dates=()):
        reason = Validation.reason(reason)
        with self._scope(True) as (repo,s):
            return self._confirm(repo,s,expected,action,reason,dates)

    def _confirm(self,repo,s,expected,action,reason,dates,policy=None):
        w = self._week(repo,expected.employee,expected.anchor)
        if w!=expected:
            raise CorrectionConflict("조회 후 근태가 변경되었습니다. 다시 조회하세요.")
        db = WeeklyAttendanceRepository(repo,w.employee)
        at,admin = int(self.now()),s.admin_id
        if action=="week":
            require(not dates,"주별 확정은 한 주 전체에 적용됩니다.")
            require(not w.active and not w.issues,"주 종료 및 일별 확정·검토 상태를 확인하세요.")
            row = db.create(w.first,w.end,at,admin)
            key = row["confirmation_id"]
            snapshot = dict(row,version=key,format_version=1,summary=w.summary,
                            days=[r.snapshot() for r in w.rows if r.term])
            audit(repo,s,WEEK,key,None,snapshot,reason,"CONFIRM")
            return key
        require(action in ("days","release","unweek"),"처리 유형 오류")
        release = action!="days"
        selected = [r for r in w.rows if r.day in dates]
        if action!="unweek":
            require(selected and len(selected)==len(dates),"해당 주의 날짜를 선택하세요.")
            for r in selected:
                require(r.confirmed==release and r.saved and not db.paid(r.day,r.day),
                        r.day+" · 확정 여부 또는 급여 마감을 확인하세요.")
                if not release:
                    require(r.term and not r.issues and not w.active,r.day+" · 확정 불가")
        else:
            require(w.active and not dates,"확정된 주를 선택하세요.")
        if release and w.active:
            key = w.active["confirmation_id"]
            require(not w.paid and db.revoke(key,at,admin,reason)==1,"급여 마감 또는 해제 충돌")
            audit(repo,s,WEEK,key,w.active,dict(w.active,revoked_at=at,revoked_by=admin),reason,"REVOKE")
        for r in selected:
            new = db.set_day(r.saved,None if release else at,None if release else admin)
            require(new,"일별 확정 충돌")
            public = lambda x:{k:v for k,v in x.items() if k!="reason"}
            post = public(new)
            if policy is not None:
                from dataclasses import asdict
                post["tolerance_policy"] = asdict(policy)
                if r.detail.records:
                    actual, plan = r.detail.records[0], r.detail.plans[0]
                    post.update(start_delta=actual.check_in_at-plan.start_at,
                                end_delta=actual.check_out_at-plan.end_at,
                                planned_net_seconds=plan.net_seconds,
                                actual_net_seconds=actual.worked_seconds)
            audit(repo,s,DAY,new["day_status_id"],public(r.saved),post,reason,
                  "REVOKE" if release else "CONFIRM")


class ConfirmedAttendanceQueryService(AttendanceConfirmationService):
    def confirmed_week(self,employee,anchor,version=None):
        with self._scope() as (repo,_):
            check(repo,employee,anchor,anchor)
            db = WeeklyAttendanceRepository(repo,employee)
            active = db.active(anchor)
            require(active,"주별 확정 전이거나 해제된 주입니다.")
            key = active["confirmation_id"]
            require(version is None or version==key,"근태 버전 변경 · 재계산 필요")
            row = repo.conn.execute("""SELECT after_json FROM audit_logs WHERE branch_id=? AND
                target_table=? AND target_id=? AND action='CONFIRM'""",(repo.branch,WEEK,key)).fetchall()
            require(len(row)==1,"확정 근거를 확인하세요.")
            data = json.loads(row[0][0] or "{}")
            require(isinstance(data,dict) and data.get("version")==key and data.get("format_version")==1
                    and data.get("days") and all(data.get(k)==v for k,v in active.items()),"확정 자료 불일치")
            return data
