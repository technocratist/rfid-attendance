"""Authorized v10 write boundary. A revision is a cancellation + linked successor."""
from contextlib import contextmanager
from dataclasses import replace
from uuid import uuid4
from app.models.substitution import SubstitutionInput, SubstitutionSnapshot, SubstitutionPreview, SubstitutionEmployee
from app.models.work_schedule import (WorkScheduleConflict, WorkScheduleNotFound,
                                     WorkScheduleValidationError)
from app.repositories.substitution_repository import SubstitutionRepository
from app.services.schedule_editor_service import ScheduleEditorService
from app.services.schedule_generation_policy import parse_day
from app.services.schedule_lock_policy import ScheduleLockPolicy
from app.services.substitution_policy import SubstitutionPolicy as Policy

TABLE = "work_schedule_substitutions"


class SubstitutionService:
    def __init__(self, access):
        self.editor = ScheduleEditorService(access)

    @contextmanager
    def _scope(self, write=False):
        with self.editor._gateway._scope(write=write) as ctx:
            sync = ctx[0]
            yield ctx, SubstitutionRepository(sync.conn, sync.branch)

    def people(self):
        """Only the fields required by the two pickers and the history list."""
        with self._scope() as (ctx, _):
            sync, repo, _ = ctx
            people = []
            while True:
                page = repo.search(sync.branch, limit=500, offset=len(people))
                people.extend(SubstitutionEmployee(e.employee_id, e.employee_code, e.name,
                                                    e.workplace_code, e.status) for e in page.items)
                if not page.items or len(people) >= page.total:
                    return tuple(people)

    def originals(self, employee_id, day):
        """Normal shifts starting on this date. No employee notes in the UI."""
        with self._scope() as (ctx, _):
            parse_day(day)
            sync, repo, session = ctx
            self.editor._gateway._employee(repo, session, employee_id)
            return tuple(replace(row, note=None) for row in
                         sync.repo.calendar_rows(sync.branch, (employee_id,), day, day)
                         if row.status == "PLANNED" and row.schedule_kind == "CONTRACTED")

    def search(self, *, employee_id=None, start_date=None, end_date=None, status=None):
        """Inclusive replacement start dates. Employee matches either side."""
        with self._scope() as (ctx, links):
            for day in (start_date, end_date):
                if day is not None:
                    parse_day(day)
            if (start_date and end_date and start_date>end_date) or status not in (None,"ACTIVE","CANCELLED"):
                raise WorkScheduleValidationError("조회 기간과 상태를 확인하세요.")
            if employee_id is not None:
                self.editor._gateway._employee(ctx[1],ctx[2],employee_id)
            return links.search(employee_id=employee_id,start_date=start_date,end_date=end_date,status=status)

    @staticmethod
    def _load(sync, links, ident):
        if not isinstance(ident,str) or not ident:
            raise WorkScheduleNotFound("원래 근무 일정을 선택하세요.")
        row = sync.repo.get(sync.branch,ident)
        if row is None:
            raise WorkScheduleNotFound("원래 근무 일정을 찾을 수 없습니다.")
        if row.schedule_kind != "CONTRACTED" or row.status != "PLANNED":
            raise WorkScheduleConflict("예정 상태의 정상 근무만 대체할 수 있습니다.")
        history = links.search(original_schedule_id=ident)
        active = [s for s in history if s.status=="ACTIVE"]
        return SubstitutionSnapshot(row,history,Policy.coverage(row,active))

    def load(self, original_schedule_id):
        with self._scope() as (ctx, links):
            return self._load(ctx[0],links,original_schedule_id)

    def _eligible(self, ctx, employee_id, day):
        snap, _, term = self.editor._read(ctx,employee_id,day)
        if snap.blocked or snap.day_type=="OFF":
            raise WorkScheduleConflict(snap.blocked or "지정 휴무일입니다.")
        return term.term_id

    @staticmethod
    def _protect(sync, employee_id, data, existing=None):
        locks = ScheduleLockPolicy(sync.conn,sync.branch,employee_id,today=sync.today,as_of=sync.as_of)
        reasons = set(locks.reasons(data,existing=existing)) - {"SUBSTITUTION_LINKED"}
        if reasons:
            raise WorkScheduleConflict("변경 제한 일정입니다. " + ", ".join(sorted(reasons)))

    def _prepare(self, ctx, links, expected, target, command):
        sync = ctx[0]
        if not isinstance(expected,SubstitutionSnapshot):
            raise WorkScheduleConflict("원래 일정을 다시 조회하세요.")
        current = self._load(sync,links,expected.original.schedule_id)
        if current != expected:
            raise WorkScheduleConflict("대타 배정 또는 원래 일정이 변경되었습니다. 다시 조회하세요.")
        orig = current.original
        term = self._eligible(ctx,orig.employee_id,orig.work_date)
        if orig.term_id is not None and orig.term_id != term:
            raise WorkScheduleConflict("원래 근무의 적용 계약이 변경되었습니다.")
        self._protect(sync,orig.employee_id,orig,orig)
        old = previous = None
        if target is not None:
            old = next((r for r in current.active if r.substitution_id==target),None)
            if old is None:
                raise WorkScheduleConflict("유효한 대타 배정을 선택하세요.")
            previous = sync.repo.get(sync.branch,old.replacement_schedule_id)
            if previous is None or previous.status!="PLANNED":
                raise WorkScheduleConflict("연결된 대타 일정을 확인하세요.")
            self._protect(sync,old.employee_id,previous,previous)
        if command is None:
            return old, previous, None
        command = self._carry_detail(links, old, command)
        Policy.validate(orig,command)
        day = orig.work_date if command.work_date is None else command.work_date
        term = self._eligible(ctx,command.employee_id,day)
        data = Policy.schedule(orig,command,term)
        others = tuple(s for s in current.active if s != old)
        coverage = Policy.coverage(orig, (*others,data))
        self._protect(sync,command.employee_id,data)
        if sync.repo.conflicts(sync.branch,command.employee_id,data.start_at,data.end_at,
                               exclude_schedule_id=previous.schedule_id if previous else None):
            raise WorkScheduleConflict("대타근무자의 다른 일정과 겹칩니다.")
        full = (orig.start_at,orig.end_at)==(data.start_at,data.end_at)
        return old, previous, SubstitutionPreview(data,coverage,full)

    @staticmethod
    def _carry_detail(links, old, command):
        if (old and isinstance(command, SubstitutionInput) and isinstance(command.detail, str)
                and not command.detail.strip() and command.reason_code == old.reason_code):
            return replace(command, detail=links.previous_detail(old.substitution_id))
        return command

    def preview(self, expected, command, *, substitution_id=None):
        with self._scope() as (ctx, links):
            if command is None:
                raise WorkScheduleValidationError("대타 입력값이 필요합니다.")
            return self._prepare(ctx,links,expected,substitution_id,command)[2]

    def register(self, expected, command):
        return self._write(expected,"CREATE",None,command,None)

    def modify(self, expected, substitution_id, command, *, reason):
        return self._write(expected,"MODIFY",substitution_id,command,reason)

    def replace(self, expected, substitution_id, command, *, reason):
        return self._write(expected,"REPLACE",substitution_id,command,reason)

    def cancel(self, expected, substitution_id, *, reason):
        return self._write(expected,"CANCEL",substitution_id,None,reason)

    def _write(self, expected, action, target, command, reason):
        with self._scope(write=True) as (ctx, links):
            sync = ctx[0]
            admin = ctx[2].admin_id
            if action != "CREATE":
                if not isinstance(target,str) or not target:
                    raise WorkScheduleValidationError("대타 배정을 선택하세요.")
                reason = Policy.reason(reason)
            if command is None and action!="CANCEL":
                raise WorkScheduleValidationError("대타 입력값이 필요합니다.")
            old, previous, plan = self._prepare(ctx,links,expected,target,command)
            command = self._carry_detail(links, old, command)
            original = expected.original.schedule_id
            label = "SUBSTITUTION_" + action
            if old:
                if plan and (action=="MODIFY") != (command.employee_id==old.employee_id):
                    raise WorkScheduleValidationError("근무자가 달라지면 교체를, 같으면 수정을 선택하세요.")
                with sync.audit.track(TABLE,target,"UPDATE",label):
                    links.cancel(old,reason,admin)
                with sync.audit.track("work_schedules",previous.schedule_id,"UPDATE",label):
                    sync.repo.cancel(sync.branch,previous.schedule_id,expected=previous)
            if plan:
                rid, ident = str(uuid4()), str(uuid4())
                with sync.audit.track("work_schedules",rid,"CREATE",label):
                    sync.repo.insert(sync.branch,command.employee_id,rid,plan.schedule)
                with sync.audit.track(TABLE,ident,"CREATE",label):
                    links.insert(ident,original,rid,command,admin,target)
            return self._load(sync,links,original)
