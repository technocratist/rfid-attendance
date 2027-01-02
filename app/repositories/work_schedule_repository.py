"""Branch-scoped v9 schedule storage, no autonomous commits, no generation.

Callers (PART 2 services) own authorization, BEGIN IMMEDIATE, audit, and
confirmed attendance/payroll protection. Repository and DB enforce identity,
interval, contract reference, revision and branch safety.
"""
import sqlite3
from datetime import date
from app.database.schema_versions import schema_version, work_schedule_schema_complete
from app.infrastructure.system_clock import local_datetime
from app.models.work_schedule import (
    WorkSchedule, WorkScheduleInput, WorkSchedulePage, ScheduleSubstitution,
    WorkScheduleConflict, WorkScheduleNotFound, WorkScheduleValidationError, WorkScheduleUnavailable,
)

_FIELDS=tuple(WorkSchedule.__dataclass_fields__)
_INPUT=tuple(WorkScheduleInput.__dataclass_fields__)
_SELECT="SELECT "+",".join("s."+f for f in _FIELDS)+" FROM work_schedules s JOIN employees e ON e.employee_id=s.employee_id"
_LINK_FIELDS=tuple(ScheduleSubstitution.__dataclass_fields__)
_LINK_SELECT="SELECT "+",".join("l."+f for f in _LINK_FIELDS)+""" FROM work_schedule_substitutions l
    JOIN work_schedules o ON o.schedule_id=l.original_schedule_id JOIN employees e ON e.employee_id=o.employee_id"""


def _date(value):
    try:
        d=date.fromisoformat(value)
        if d.isoformat()!=value or not 1970<=d.year<=9998:
            raise ValueError
    except (ValueError,TypeError):
        raise WorkScheduleValidationError("근무일은 실제 YYYY-MM-DD 날짜여야 합니다.") from None
    return value


def _id(value):
    if not isinstance(value,str) or not value.strip() or len(value)>128 or "\x00" in value:
        raise WorkScheduleValidationError("식별자를 확인하세요.")
    return value


def _interval(start,end):
    if type(start) is not int or type(end) is not int or not 0<=start<end<=2**63-1:
        raise WorkScheduleValidationError("근무 시작·종료 시각을 확인하세요.")


def _validate(data, *, allow_legacy=False):
    if not isinstance(data,WorkScheduleInput):
        raise WorkScheduleValidationError("근무 일정 입력값을 확인하세요.")
    _date(data.work_date)
    _interval(data.start_at,data.end_at)
    try:
        if local_datetime(data.start_at).date().isoformat()!=data.work_date or data.end_at-data.start_at>86400:
            raise ValueError
        local_datetime(data.end_at)
    except (ValueError,OverflowError,OSError):
        raise WorkScheduleValidationError("KST 근무일과 근무 구간을 확인하세요.") from None
    gross=data.end_at-data.start_at
    if (type(data.planned_break_seconds) is not int or not 0<=data.planned_break_seconds<gross
            or type(data.contracted_seconds) is not int or not 0<=data.contracted_seconds<=gross-data.planned_break_seconds):
        raise WorkScheduleValidationError("휴게시간·소정근로시간을 확인하세요.")
    if (data.break_start_at is None)!=(data.break_end_at is None):
        raise WorkScheduleValidationError("휴게 시작과 종료 시각을 함께 지정하세요.")
    if data.break_start_at is not None:
        if (type(data.break_start_at) is not int or type(data.break_end_at) is not int
                or not data.start_at<=data.break_start_at<data.break_end_at<=data.end_at
                or data.break_end_at-data.break_start_at!=data.planned_break_seconds):
            raise WorkScheduleValidationError("휴게 구간과 휴게시간이 일치하지 않습니다.")
    if data.schedule_kind not in ("CONTRACTED","EXTRA") or (data.schedule_kind=="EXTRA" and data.contracted_seconds!=0):
        raise WorkScheduleValidationError("일정 유형과 소정근로시간을 확인하세요.")
    if data.source not in (("MANUAL","GENERATED","LEGACY") if allow_legacy else ("MANUAL","GENERATED")):
        raise WorkScheduleValidationError("일정 출처를 확인하세요.")
    if data.term_id is not None:
        _id(data.term_id)
    if data.source=="GENERATED" and (data.term_id is None or data.schedule_kind!="CONTRACTED"):
        raise WorkScheduleValidationError("자동 일정은 고정·변동 계약의 정상 근무를 연결해야 합니다.")
    if data.note is not None and (not isinstance(data.note,str) or len(data.note)>500 or "\x00" in data.note):
        raise WorkScheduleValidationError("메모는 500자 이내여야 합니다.")


class WorkScheduleRepository:
    def __init__(self,conn):
        if schema_version(conn) not in (9, 10, 11, 12) or not work_schedule_schema_complete(conn):
            raise WorkScheduleUnavailable("근무 일정에는 올바른 v9~v12 DB가 필요합니다.")
        self.conn=conn

    def _require_write(self):
        if not self.conn.in_transaction or self.conn.execute("PRAGMA foreign_keys").fetchone()[0]!=1:
            raise RuntimeError("Work schedule writes require a caller-owned transaction with foreign keys")

    def get(self,branch_id,schedule_id):
        row=self.conn.execute(_SELECT+" WHERE e.branch_id=? AND s.schedule_id=?",(branch_id,schedule_id)).fetchone()
        return WorkSchedule(**dict(row)) if row is not None else None

    def search(self,branch_id,*,employee_id=None,start_date=None,end_date=None,status=None,
               source=None,term_id=None,limit=100,offset=0):
        if type(limit) is not int or not 1<=limit<=500 or type(offset) is not int or not 0<=offset<=2**31-1:
            raise WorkScheduleValidationError("조회 범위를 확인하세요.")
        if start_date is not None: _date(start_date)
        if end_date is not None: _date(end_date)
        if start_date is not None and end_date is not None and end_date<start_date:
            raise WorkScheduleValidationError("조회 날짜 순서를 확인하세요.")
        if status not in (None,"PLANNED","CANCELLED") or source not in (None,"LEGACY","MANUAL","GENERATED"):
            raise WorkScheduleValidationError("조회 상태를 확인하세요.")
        clauses=["e.branch_id=?"]
        args=[branch_id]
        for field,op,value in (("employee_id","=",employee_id),("work_date",">=",start_date),
                                ("work_date","<=",end_date),("status","=",status),("source","=",source),("term_id","=",term_id)):
            if value is not None:
                clauses.append(f"s.{field}{op}?")
                args.append(value)
        where=" WHERE "+" AND ".join(clauses)
        total=self.conn.execute("SELECT count(*) FROM work_schedules s JOIN employees e ON e.employee_id=s.employee_id"+where,args).fetchone()[0]
        rows=self.conn.execute(_SELECT+where+" ORDER BY s.work_date,s.start_at,s.schedule_id LIMIT ? OFFSET ?",(*args,limit,offset))
        return WorkSchedulePage(tuple(WorkSchedule(**dict(r)) for r in rows),total,limit,offset)

    def calendar_rows(self,branch_id,employee_ids,start_date,end_date):
        """All planned/cancelled rows for visible scoped employees, no truncation."""
        _date(start_date)
        _date(end_date)
        if end_date < start_date:
            raise WorkScheduleValidationError("조회 날짜 순서를 확인하세요.")
        ids=tuple(dict.fromkeys(employee_ids))
        result=[]
        for i in range(0,len(ids),400):
            part=ids[i:i+400]
            marks=",".join("?" for _ in part)
            rows=self.conn.execute(_SELECT+f""" WHERE e.branch_id=? AND e.deleted_at IS NULL
                AND s.employee_id IN ({marks}) AND s.work_date>=? AND s.work_date<=?
                ORDER BY s.work_date,s.start_at,s.schedule_id""",
                (branch_id,*part,start_date,end_date))
            result.extend(WorkSchedule(**dict(r)) for r in rows)
        return tuple(sorted(result,key=lambda r:(r.work_date,r.start_at,r.schedule_id)))

    def conflicts(self,branch_id,employee_id,start_at,end_at,*,exclude_schedule_id=None):
        """All active intervals intersecting [start,end), regardless of work_date."""
        _interval(start_at,end_at)
        rows=self.conn.execute(_SELECT+""" WHERE e.branch_id=? AND s.employee_id=?
            AND s.status='PLANNED' AND s.start_at<? AND ?<s.end_at
            AND (? IS NULL OR s.schedule_id<>?) ORDER BY s.start_at,s.schedule_id""",
            (branch_id,employee_id,end_at,start_at,exclude_schedule_id,exclude_schedule_id))
        return tuple(WorkSchedule(**dict(r)) for r in rows)

    def _validate_scope(self,branch_id,employee_id,data):
        if not self.conn.execute("""SELECT 1 FROM employees WHERE branch_id=? AND employee_id=?
                                    AND deleted_at IS NULL AND hired_on<=?
                                    AND (resigned_on IS NULL OR ?<=resigned_on)""",
             (branch_id,employee_id,data.work_date,data.work_date)).fetchone():
            raise WorkScheduleNotFound("근무일에 유효한 직원을 찾을 수 없습니다.")
        if data.term_id is not None and not self.conn.execute("""SELECT 1 FROM employment_terms
              WHERE term_id=? AND employee_id=? AND effective_from<=?
              AND (effective_to IS NULL OR ?<effective_to)""",
              (data.term_id,employee_id,data.work_date,data.work_date)).fetchone():
            raise WorkScheduleValidationError("근로계약 적용 기간을 확인하세요.")

    def _expected(self,branch_id,schedule_id,expected):
        before=self.get(branch_id,schedule_id)
        if before is None:
            raise WorkScheduleNotFound("근무 일정을 찾을 수 없습니다.")
        if not isinstance(expected,WorkSchedule) or before!=expected or before.status!="PLANNED":
            raise WorkScheduleConflict("근무 일정이 변경되었거나 취소되었습니다.")
        return before

    def insert(self,branch_id,employee_id,schedule_id,data):
        self._require_write()
        _id(schedule_id)
        _validate(data)
        self._validate_scope(branch_id,employee_id,data)
        if self.conflicts(branch_id,employee_id,data.start_at,data.end_at):
            raise WorkScheduleConflict("근무 일정이 겹칩니다.")
        try:
            self.conn.execute("INSERT INTO work_schedules(schedule_id,employee_id,"+",".join(_INPUT)+") VALUES("+
                ",".join("?" for _ in range(2+len(_INPUT)))+")",
                (schedule_id,employee_id,*(getattr(data,f) for f in _INPUT)))
        except sqlite3.IntegrityError:
            raise WorkScheduleConflict("근무 일정 저장 제약조건을 확인하세요.") from None
        return self.get(branch_id,schedule_id)

    def update(self,branch_id,schedule_id,data,*,expected):
        self._require_write()
        before=self._expected(branch_id,schedule_id,expected)
        _validate(data,allow_legacy=before.source=="LEGACY")
        self._validate_scope(branch_id,before.employee_id,data)
        if before.as_input()==data:
            return before
        if self.conflicts(branch_id,before.employee_id,data.start_at,data.end_at,exclude_schedule_id=schedule_id):
            raise WorkScheduleConflict("근무 일정이 겹칩니다.")
        try:
            cur=self.conn.execute("UPDATE work_schedules SET "+",".join(f+"=?" for f in _INPUT)+
                ",revision=revision+1,updated_at=unixepoch() WHERE schedule_id=? AND revision=?",
                (*(getattr(data,f) for f in _INPUT),schedule_id,before.revision))
        except sqlite3.IntegrityError:
            raise WorkScheduleConflict("근무 일정 변경 제약조건을 확인하세요.") from None
        if cur.rowcount!=1: raise WorkScheduleConflict("근무 일정이 변경되었습니다.")
        return self.get(branch_id,schedule_id)

    def cancel(self,branch_id,schedule_id,*,expected):
        self._require_write()
        before=self._expected(branch_id,schedule_id,expected)
        try:
            cur=self.conn.execute("""UPDATE work_schedules SET status='CANCELLED',revision=revision+1,
                   updated_at=unixepoch() WHERE schedule_id=? AND revision=?""",(schedule_id,before.revision))
        except sqlite3.IntegrityError:
            raise WorkScheduleConflict("근무 일정 취소 제약조건을 확인하세요.") from None
        if cur.rowcount!=1: raise WorkScheduleConflict("근무 일정이 변경되었습니다.")
        return self.get(branch_id,schedule_id)

    def get_substitution(self,branch_id,substitution_id):
        row=self.conn.execute(_LINK_SELECT+" WHERE e.branch_id=? AND l.substitution_id=?",(branch_id,substitution_id)).fetchone()
        return ScheduleSubstitution(**dict(row)) if row is not None else None

    def substitutions(self,branch_id,schedule_id,*,active_only=False):
        rows=self.conn.execute(_LINK_SELECT+""" WHERE e.branch_id=? AND
            (l.original_schedule_id=? OR l.replacement_schedule_id=?)
            AND (?=0 OR l.status='ACTIVE') ORDER BY l.created_at,l.substitution_id""",
            (branch_id,schedule_id,schedule_id,int(active_only)))
        return tuple(ScheduleSubstitution(**dict(r)) for r in rows)

    def link_substitution(self,branch_id,substitution_id,original_schedule_id,replacement_schedule_id,*,reason,admin_id):
        self._require_write()
        _id(substitution_id)
        if not self.get(branch_id,original_schedule_id) or not self.get(branch_id,replacement_schedule_id):
            raise WorkScheduleNotFound("원래 일정 또는 대타 일정을 찾을 수 없습니다.")
        if not isinstance(reason,str) or not 1<=len(reason.strip())<=500 or "\x00" in reason:
            raise WorkScheduleValidationError("대타 사유를 확인하세요.")
        try:
            self.conn.execute("""INSERT INTO work_schedule_substitutions(substitution_id,original_schedule_id,
                replacement_schedule_id,reason,created_by) VALUES(?,?,?,?,?)""",
                (substitution_id,original_schedule_id,replacement_schedule_id,reason.strip(),admin_id))
        except sqlite3.IntegrityError:
            raise WorkScheduleConflict("대타 연결 제약조건을 확인하세요.") from None
        return self.get_substitution(branch_id,substitution_id)

    def cancel_substitution(self,branch_id,substitution_id,*,expected,admin_id):
        self._require_write()
        before=self.get_substitution(branch_id,substitution_id)
        if before is None: raise WorkScheduleNotFound("대타 연결을 찾을 수 없습니다.")
        if before!=expected or before.status!="ACTIVE": raise WorkScheduleConflict("대타 연결이 변경되었습니다.")
        try:
            cur=self.conn.execute("""UPDATE work_schedule_substitutions SET status='CANCELLED',
                cancelled_at=unixepoch(),cancelled_by=? WHERE substitution_id=? AND status='ACTIVE'""",
                (admin_id,substitution_id))
        except sqlite3.IntegrityError:
            raise WorkScheduleConflict("대타 연결 취소 제약조건을 확인하세요.") from None
        if cur.rowcount!=1: raise WorkScheduleConflict("대타 연결이 변경되었습니다.")
        return self.get_substitution(branch_id,substitution_id)
