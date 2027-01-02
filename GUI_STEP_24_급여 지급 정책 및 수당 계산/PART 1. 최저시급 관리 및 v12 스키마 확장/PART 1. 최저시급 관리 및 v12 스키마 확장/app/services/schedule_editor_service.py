"""One work date, one employee, one authorized transaction per command."""
from app.database.schema_versions import schema_version
from dataclasses import dataclass, replace
from uuid import uuid4
import json

from app.models.employment_term import EmploymentTermError
from app.models.work_schedule import (WorkSchedule, WorkScheduleConflict, WorkScheduleInput,
                                      WorkScheduleValidationError)
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.services.schedule_generation_policy import day_epoch, parse_day, schedule_on
from app.services.schedule_generation_service import ScheduleGenerationService
from app.services.schedule_lock_policy import ScheduleLockPolicy


@dataclass(frozen=True)
class DaySnapshot:
    employee_id: str
    work_date: str
    employee_revision: int
    term_id: str | None
    term_version: tuple
    rows: tuple[WorkSchedule, ...]
    day_type: str | None
    day_version: tuple
    blocked: str = ""
    linked: tuple[str, ...] = ()
    can_substitute: bool = False
    cancelled_substitutes: frozenset[str] = frozenset()


def shift_input(day, term_id, start, end, pause="", resume="", *, kind="CONTRACTED"):
    try:
        times = parse_fixed_schedule(1, start, end, pause, resume)
    except EmploymentTermError as exc:
        raise WorkScheduleValidationError(str(exc)) from None
    midnight = day_epoch(parse_day(day))

    def instant(key):
        value = times[key + "_minute"]
        return None if value is None else midnight + 60 * value

    return WorkScheduleInput(day, instant("work_start"), instant("work_end"),
        times["daily_break_seconds"], times["weekly_contract_seconds"] if kind=="CONTRACTED" else 0,
        schedule_kind=kind, term_id=term_id, break_start_at=instant("break_start"),
        break_end_at=instant("break_end"))


class ScheduleEditorService:
    def __init__(self, access):
        self._gateway = ScheduleGenerationService(access)

    def load_day(self, employee_id, work_date):
        with self._gateway._scope() as ctx:
            return self._read(ctx, employee_id, work_date)[0]

    def _read(self, ctx, employee_id, work_date):
        sync, repo, session = ctx
        day = parse_day(work_date)
        employee = self._gateway._employee(repo, session, employee_id)
        try:
            term = sync.terms.applicable(sync.branch, employee_id, work_date)
        except EmploymentTermError:
            raise WorkScheduleConflict("적용 계약을 확인하세요.") from None
        rows = sync.repo.calendar_rows(sync.branch, (employee_id,), work_date, work_date)
        state = sync.conn.execute("""SELECT day_status_id,day_type,attendance_status,reviewed_at,
            updated_at,(SELECT max(rowid) FROM audit_logs WHERE target_table='work_day_status'
            AND target_id=d.day_status_id AND branch_id=?) FROM work_day_status d
            WHERE employee_id=? AND work_date=?""", (sync.branch, employee_id, work_date)).fetchone()
        block = ""
        if day < sync.today:
            block = "과거 근무일은 변경할 수 없습니다."
        elif (employee.status != "ACTIVE" or employee.hired_on > work_date
              or (employee.resigned_on and work_date > employee.resigned_on)):
            block = "재직 기간과 직원 상태를 확인하세요."
        elif term is None:
            block = "해당 날짜에 유효한 근로계약이 없습니다."
        elif state and (state[2] != "PENDING" or state[3] is not None or state[1] in ("HOLIDAY","WEEKLY_REST")):
            block = "검토·확정 근태 또는 보호된 휴일입니다."
        version = () if not term else (term.effective_from, term.effective_to, term.conditions_confirmed,
                                        term.schedule_type, term.effective_weekday_templates, term.variable_shifts)
        from app.repositories.calendar_query_repository import CalendarQueryRepository
        calendar = CalendarQueryRepository(sync.conn)
        links = calendar.active_links(sync.branch, tuple(r.schedule_id for r in rows))
        protected = tuple(sorted({sid for link in links for sid in (link.original_id,link.replacement_id)}))
        snap = DaySnapshot(employee_id, work_date, employee.revision, term.term_id if term else None,
                           version, rows, state[1] if state else None, tuple(state or ()), block, protected, schema_version(sync.conn) in (10, 11, 12),
                           calendar.cancelled_replacements(sync.branch,rows))
        return snap, employee, term

    def change(self, expected, action, reason, *, schedule_id=None, start="", end="", pause="", resume="",
               kind="CONTRACTED"):
        if not isinstance(expected, DaySnapshot):
            raise WorkScheduleConflict("일정을 다시 조회하세요.")
        if (not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300
                or not reason.strip().isprintable()):
            raise WorkScheduleValidationError("변경 사유는 한 줄로 1~300자 입력하세요.")
        if action not in ("ADD","EDIT","CANCEL","RESTORE","OFF","CLEAR_OFF"):
            raise WorkScheduleValidationError("변경 작업을 선택하세요.")
        reason = reason.strip()
        with self._gateway._scope(write=True) as ctx:
            sync = ctx[0]
            eid, day = expected.employee_id, expected.work_date
            current, employee, term = self._read(ctx, eid, day)
            if current != expected:
                raise WorkScheduleConflict("다른 변경이 있습니다. 다시 조회한 뒤 시도하세요.")
            if current.blocked:
                raise WorkScheduleConflict(current.blocked)
            if (current.day_type == "OFF") != (action == "CLEAR_OFF"):
                raise WorkScheduleConflict("지정 휴무 상태를 확인하세요. 휴무일은 먼저 휴무를 해제하세요.")
            locks = ScheduleLockPolicy(sync.conn, sync.branch, eid, today=sync.today, as_of=sync.as_of)

            def protect(data, existing=None):
                reasons = locks.reasons(data, existing=existing)
                if reasons:
                    raise WorkScheduleConflict("출퇴근·근태 검토·확정 급여 또는 대타 연결로 보호된 일정입니다. "
                                               + ", ".join(reasons))

            def cancel(row, label):
                protect(row, row)
                with sync.audit.track("work_schedules", row.schedule_id, "UPDATE", label+" | "+reason):
                    # The v9 cancellation trigger only allows a status change.
                    # Mark explicit overrides before cancellation, in this same savepoint.
                    if row.source != "MANUAL" or row.term_id is None:
                        row = sync.repo.update(sync.branch, row.schedule_id,
                            replace(row.as_input(), source="MANUAL", term_id=term.term_id), expected=row)
                    sync.repo.cancel(sync.branch, row.schedule_id, expected=row)

            if action in ("OFF", "CLEAR_OFF"):
                midnight = day_epoch(parse_day(day))
                protect(WorkScheduleInput(day, midnight, midnight+86400))
                if action == "OFF":
                    for row in current.rows:
                        if row.status == "PLANNED":
                            cancel(row, "휴무 지정 취소분")
                    new_type = "OFF"
                else:
                    prior = sync.conn.execute("""SELECT before_json FROM audit_logs
                        WHERE branch_id=? AND target_table='work_day_status' AND target_id=?
                        ORDER BY rowid DESC LIMIT 1""", (sync.branch, current.day_version[0])).fetchone()
                    previous = (json.loads(prior[0]) or {}).get("day_type") if prior and prior[0] else None
                    if previous in ("CONTRACTED","EXTRA"):
                        new_type = previous
                    else:
                        new_type = "CONTRACTED" if schedule_on(term, employee, parse_day(day)) else "EXTRA"
                self._set_day(sync, current, new_type, reason)
            else:
                old = None
                if action != "ADD":
                    old = next((s for s in current.rows if s.schedule_id == schedule_id), None)
                    required = "CANCELLED" if action == "RESTORE" else "PLANNED"
                    if old is None or old.status != required or old.term_id not in (None, term.term_id):
                        raise WorkScheduleConflict("현재 계약에 해당하는 일정을 선택하세요.")
                    protect(old, old)
                if action == "CANCEL":
                    cancel(old, "일정 취소")
                else:
                    if action == "RESTORE":
                        # A synchronization cancellation is contract history, not a user exception.
                        if old.source != "MANUAL" or sync.repo.substitutions(sync.branch, old.schedule_id):
                            raise WorkScheduleConflict("계약 변경 또는 대타 이력은 직접 복원할 수 없습니다.")
                        prefix = "일정 복원 "+old.schedule_id+" | "
                        if sync.conn.execute("""SELECT 1 FROM audit_logs WHERE branch_id=?
                            AND target_table='work_schedules' AND action='CREATE'
                            AND substr(reason,1,length(?))=? LIMIT 1""",
                            (sync.branch,prefix,prefix)).fetchone():
                            raise WorkScheduleConflict("이미 복원한 이력입니다. 최근 일정을 선택하세요.")
                        data = replace(old.as_input(), term_id=term.term_id)
                    else:
                        data = shift_input(day, term.term_id, start, end, pause, resume,
                                           kind=old.schedule_kind if old else kind)
                    protect(data)
                    if action == "EDIT":
                        if old.planned_break_seconds and old.break_start_at is None and not data.planned_break_seconds:
                            raise WorkScheduleValidationError("기존 휴게시간에 해당하는 구간을 입력하세요.")
                        data = replace(data, note=old.note)
                        if data == replace(old.as_input(), source="MANUAL", term_id=term.term_id):
                            raise WorkScheduleValidationError("변경한 근무·휴게시간이 없습니다.")
                        with sync.audit.track("work_schedules", old.schedule_id, "UPDATE", "일정 수정 | "+reason):
                            sync.repo.update(sync.branch, old.schedule_id, data, expected=old)
                    else:
                        ident = str(uuid4())
                        label = "일정 복원 "+old.schedule_id if old else "일정 추가"
                        with sync.audit.track("work_schedules", ident, "CREATE", label+" | "+reason):
                            sync.repo.insert(sync.branch, eid, ident, data)
            return self._read(ctx, eid, day)[0]

    @staticmethod
    def _set_day(sync, current, day_type, reason):
        exists = bool(current.day_version)
        ident = current.day_version[0] if exists else str(uuid4())
        label = "휴무 지정" if day_type == "OFF" else "휴무 해제"
        with sync.audit.track("work_day_status", ident, "UPDATE" if exists else "CREATE", label+" | "+reason):
            if exists:
                sync.conn.execute("""UPDATE work_day_status SET day_type=?,updated_at=unixepoch()
                    WHERE day_status_id=?""", (day_type, ident))
            else:
                sync.conn.execute("""INSERT INTO work_day_status(day_status_id,employee_id,work_date,day_type)
                    VALUES(?,?,?,?)""", (ident,current.employee_id,current.work_date,day_type))
