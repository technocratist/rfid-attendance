"""Explicit administrator approval. Never infer a missing punch or deduct planned breaks."""
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from uuid import uuid4

from app.models.calendar_query import CalendarDayStatus as Status
from app.models.employee import WORKPLACES
from app.models.work_schedule import WorkScheduleError
from app.repositories.attendance_bulk import AttendanceBulkConfirmationRepository
from app.services.attendance_confirmation import AttendanceConfirmationService
from app.services.attendance_decision import (CorrectionError, Validation, WorkAllocationService,
    require, local_datetime, AttendanceLockPolicy)
from app.services.calendar_day_status_policy import classify_day
from app.services.calendar_statistics import shift_views
from app.services.schedule_generation_policy import valid_term

DAY = timedelta(days=1)


@dataclass(frozen=True)
class Candidate:
    employee: str
    code: str
    name: str
    first: str
    last: str
    state: str
    note: str
    evidence: tuple = field(repr=False)
    anchor: str = ""


@dataclass(frozen=True)
class Preview:
    first: str
    last: str
    site: str | None
    mode: str
    actor: str
    branch: str
    rows: tuple


@dataclass(frozen=True)
class Result:
    batch_id: str
    rows: tuple


class AttendanceAutoAllocationService(WorkAllocationService):
    @staticmethod
    def parts(dist):
        require(not dist.stale and len(dist.plans)==1, "실적 재배분 필요")
        parts = dist.suggest()
        require(len(parts)==1 and parts[0].kind=="NORMAL", "복수 배분 또는 대타 확인")
        dist.validate(parts)
        return parts

    def ensure(self,repo,session,dist,reason):
        parts = self.parts(dist)
        if not dist.saved:
            self._store_parts(repo,session,dist,parts,reason,False)


class AttendanceAutoDecisionPolicy:
    @staticmethod
    def assess(row, calendar, problems, limit, now):
        d = row.detail
        today = local_datetime(now).date().isoformat()
        require(not problems, " · ".join(sorted(problems)))
        require(not d.leave, "승인 휴가·결근 확인")
        require(calendar.status!=Status.REVIEW, "계약·일정 검토")
        require(not row.events, "RFID 이벤트 검토 필요")
        saved = row.saved
        if not d.records:
            require(not d.plans, "출근 누락")
            require(calendar.status==Status.REGULAR_OFF, "정기 휴무 미확인 · 일정 검토")
            require(row.day<today, "휴무일 종료 전")
            status, counts = "NOT_REQUIRED", 0
        else:
            require(len(d.records)==1 and len(d.plans)==1, "일정·실적 연결 검토")
            r, p = d.records[0], d.plans[0]
            require(p.kind=="NORMAL" and not p.substitution_ids and len(p.segments)==1,
                    "대타·추가 근무 확인")
            require(r.status=="COMPLETED" and not r.missing_checkout and r.check_out_at,
                    "퇴근 누락·검토 기록")
            require(r.check_in_event_id and r.check_out_event_id and r.entry_source!="MANUAL",
                    "RFID 원본 태그 확인")
            require(r.confirmed_at is None and r.check_out_at<=now and p.end_at<=now,"종료·확정 상태 확인")
            require(0<r.check_out_at-r.check_in_at<limit, "장시간 또는 시간 이상")
            require(r.check_in_at>=p.start_at and r.check_out_at<=p.end_at,"예정 외 근무 확인")
            require(not d.late and not d.early,"지각·조퇴 의심")
            require(r.worked_seconds is not None and r.worked_seconds>0,"실제 휴게 확인 필요")
            require(sum(x.duration_seconds for x in r.breaks)==p.effective_break_seconds,
                    "예정·실제 휴게 차이")
            require(len(d.allocations)==1,"실적 배분 확인")
            AttendanceAutoAllocationService.parts(d.allocations[0])
            status, counts = "WORKED", 1
        if saved:
            require(saved["attendance_status"]!="REVIEW","수동 검토 필요")
            if saved.get("reviewed_by") or saved["attendance_status"]!="PENDING":
                require(saved["attendance_status"]==status and saved["counts_as_attended"]==counts
                        and not saved["late_seconds"] and not saved["early_leave_seconds"]
                        and (not d.records or d.allocations[0].saved), "기존 판정 확인")
                require(not row.issues, " · ".join(row.issues))
        return status


class AttendanceBulkConfirmationService(AttendanceConfirmationService):
    def _bounds(self,first,last,site,mode):
        try:
            a,b = date.fromisoformat(first),date.fromisoformat(last)
        except (ValueError,TypeError):
            raise CorrectionError("조회 날짜를 확인하세요.") from None
        require(a.isoformat()==first and b.isoformat()==last and date(1970,1,8)<=a<=b
                and (b-a).days<=365 and b<=local_datetime(int(self.now())).date(),
                "오늘까지 최대 366일을 선택하세요.")
        require(site in (None,"",*WORKPLACES) and mode in ("day","week"),"지점·확정 유형 확인")
        return a,b

    def preview(self, first, last, site=None, mode="day"):
        a,b = self._bounds(first,last,site,mode)
        with self._scope() as (repo,s):
            return Preview(first,last,site,mode,s.admin_id,s.branch_id,
                           tuple(self._rows(repo,a,b,site,mode)))

    def _rows(self,repo,a,b,site,mode,employee=None):
        start = a-6*DAY if mode=="week" else a
        store = AttendanceBulkConfirmationRepository(repo)
        staff, terms, raw, types, links, cancelled, problems = store.load(start,b,site,employee)
        contracts, shifts, invalid = defaultdict(list),defaultdict(list),set()
        for t in terms:
            contracts[t.employee_id].append(t)
            try:
                valid_term(t)
            except WorkScheduleError:
                invalid.add(t.term_id)
        for p in shift_views(raw,links,cancelled):
            shifts[p.employee_id,p.work_date].append(p)
        now = int(self.now())
        for person in staff:
            emp = person.employee_id
            info = (emp,person.employee_code,person.name)
            weeks = {}
            seen = set()
            for i in range((b-start).days+1):
                dt = start+i*DAY
                day = dt.isoformat()
                if not person.hired_on<=day<=(person.resigned_on or "9999-12-31"):
                    continue
                key = emp,day
                cal = classify_day(person,dt,contracts[emp],tuple(shifts[key]),types.get(key),invalid)
                if not cal.contract_id:
                    if mode=="day":
                        yield Candidate(*info,day,day,"review","유효 계약 확인",())
                    continue
                if day not in weeks:
                    w = self._week(repo,emp,day)
                    weeks.update((r.day,w) for r in w.rows)
                w = weeks[day]
                if mode=="week":
                    last = w.rows[-1].day
                    if last<a.isoformat() or last>b.isoformat() or w.first in seen:
                        continue
                    seen.add(w.first)
                    state = "done" if w.active else "review" if w.issues else "ready"
                    msg = "주 확정 완료" if w.active else " · ".join(w.issues) or "주 확정 가능"
                    yield Candidate(*info,w.first,last,state,msg,(w,person.workplace_code,person.revision),w.anchor)
                    continue
                row = next(r for r in w.rows if r.day==day)
                evidence = (row,cal,person.workplace_code,person.status,person.revision,store.limit)
                state,note = "done","일 확정 완료"
                if not row.confirmed:
                    try:
                        require(row.term and row.term["week_start_weekday"]==date.fromisoformat(w.first).weekday(),
                                "주 시작 요일 변경 확인")
                        require(not w.active,"주 확정")
                        require(not row.external, " · ".join(row.external))
                        if row.detail.records and row.detail.records[0].check_out_at:
                            last_day = local_datetime(row.detail.records[0].check_out_at-1).date().isoformat()
                            if last_day>day and not (row.detail.allocations and row.detail.allocations[0].saved):
                                AttendanceLockPolicy.check(repo.conn,emp,day,last_day,None)
                        status = AttendanceAutoDecisionPolicy.assess(row,cal,problems.get(key,()),store.limit,now)
                        state,note = "ready","정상 근무" if status=="WORKED" else "정기 휴무"
                    except CorrectionError as exc:
                        state,note = "review",str(exc)
                yield Candidate(*info,day,day,state,note,evidence,w.anchor)

    def _days(self,repo,s,rows,reason):
        emp = rows[0].employee
        allocator = AttendanceAutoAllocationService(self.access,now=self.now)
        groups = defaultdict(list)
        for item in rows:
            day = item.first
            d = item.evidence[0].detail
            if not item.evidence[0].saved.get("reviewed_by"):
                if d.records:
                    allocator.ensure(repo,s,d.allocations[0],reason)
                d = self._day(repo,emp,day)
                require(not d.issues and d.proposal in ("WORKED","NOT_REQUIRED"),"판정 재검토 필요")
                self._store_day(repo,s,d,d.proposal,int(d.proposal=="WORKED"),0,0,reason)
            groups[item.anchor].append(day)
        for anchor, dates in groups.items():
            week = self._week(repo,emp,anchor)
            self._confirm(repo,s,week,"days",reason,dates)

    def execute(self,preview,reason,*,progress=None):
        require(isinstance(preview,Preview),"미리보기를 다시 조회하세요.")
        a,b = self._bounds(preview.first,preview.last,preview.site,preview.mode)
        batch = str(uuid4())
        reason = Validation.reason(reason)
        require(len(reason)<=450,"일괄 사유는 450자 이내로 입력하세요.")
        reason = "[일괄 "+batch+"] "+reason
        groups = defaultdict(list)
        results = list(preview.rows)
        for i,item in enumerate(preview.rows):
            if item.state=="ready":
                groups[item.employee].append(i)
        require(groups,"확정 가능한 항목이 없습니다.")
        for index,(emp,ids) in enumerate(groups.items(),1):
            try:
                with self._scope(True) as (repo,s):
                    require((preview.actor,preview.branch)==(s.admin_id,s.branch_id),"세션 변경")
                    fresh = {x.first:x for x in self._rows(repo,a,b,preview.site,preview.mode,emp)}
                    current = [fresh.get(preview.rows[i].first) for i in ids]
                    require(len(set(preview.rows[i].first for i in ids))==len(ids) and
                            all(x and x.state=="ready" and x==preview.rows[i] for i,x in zip(ids,current)),
                            "미리보기 이후 변경 · 다시 조회하세요.")
                    if preview.mode=="day":
                        self._days(repo,s,current,reason)
                    else:
                        for x in current:
                            self._confirm(repo,s,x.evidence[0],"week",reason,())
            except (CorrectionError,WorkScheduleError) as exc:
                state,note = "failed",str(exc)
            else:
                state,note = "success","확정 완료"
            for i in ids:
                results[i] = replace(preview.rows[i],state=state,note=note)
            if progress is not None:
                progress(index,len(groups))
        return Result(batch,tuple(results))
