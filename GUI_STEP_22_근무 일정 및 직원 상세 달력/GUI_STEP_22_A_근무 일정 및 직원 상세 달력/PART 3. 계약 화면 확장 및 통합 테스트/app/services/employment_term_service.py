"""Authenticated, transactional contract administration (STEP 19.8/19.9)."""
from contextlib import contextmanager
from dataclasses import replace
import sqlite3
from uuid import uuid4, UUID

from app.database.schema_versions import PROFILE_SCHEMA_VERSIONS, work_schedule_schema_complete
from app.database.schema_versions import schema_version, profile_schema_complete, conditions_schema_complete, CONDITION_COLUMNS, SCHEDULE_COLUMNS, schedule_schema_complete, variable_schema_complete
from app.infrastructure.system_clock import today_kst
from app.models.audit import AuditActor
from app.models.employee_roster import EmployeeRosterItem, EmployeeRosterPage
from app.models.auth import ADMIN, SUPER_ADMIN, SessionRequired
from app.models.work_schedule import WorkScheduleError
from app.models.schedule_plan import ContractSchedulePreview
from app.services.schedule_sync_policy import ScheduleSyncPolicy, prospective_term
from app.models.employment_term import (
    EmploymentTerm, EmploymentTermOverview, EmploymentTermConflict, EmploymentTermNotFound,
    EmploymentTermOverlap, EmploymentTermStateError, EmploymentTermUnavailable,
    EmploymentTermValidationError,
)
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.audit_service import AuditService
from app.services.employee_policy import validate_search
from app.services.employee_roster_order import employee_pages, order_items
from app.services.employment_term_policy import (
    affected_windows, identifier, normalize_term, term_date, validate_employee_period,
)


class EmploymentTermService:
    """Use an issued admin session; never accept a caller-selected branch or DB.

    All writes, overlap checks, previous-term closure and audit entries are
    atomic under the session's BEGIN IMMEDIATE transaction.
    """

    def __init__(self, access: AdminSessionAccess):
        if not isinstance(access, AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access = access

    @contextmanager
    def _scope(self, *, write=False):
        with self._access.authorized_connection(write=write) as (conn, session):
            if (session.role not in (ADMIN, SUPER_ADMIN) or schema_version(conn) not in PROFILE_SCHEMA_VERSIONS
                    or not profile_schema_complete(conn)
                    or (schema_version(conn) >= 5 and not conditions_schema_complete(conn))
                    or (schema_version(conn) >= 6 and not schedule_schema_complete(conn))
                    or (schema_version(conn) >= 7 and not variable_schema_complete(conn))
                    or (schema_version(conn) >= 9 and not work_schedule_schema_complete(conn))):
                raise EmploymentTermUnavailable("근로계약 관리에는 v4 이상 DB가 필요합니다.")
            try:
                columns = {r[1] for r in conn.execute("PRAGMA table_info(employment_terms)")}
                guards = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_schema WHERE type='trigger' AND tbl_name='employment_terms'")}
                if not (set(EmploymentTerm.__dataclass_fields__) - {"variable_shifts", "weekday_templates"} - (CONDITION_COLUMNS if schema_version(conn) == 4 else set()) - (SCHEDULE_COLUMNS if schema_version(conn) < 6 else set())) <= columns or not {
                    "employment_terms_overlap_insert", "employment_terms_overlap_update",
                } <= guards:
                    raise EmploymentTermUnavailable("근로계약 DB 구조가 올바르지 않습니다.")
                yield EmploymentTermRepository(conn), session
            except WorkScheduleError as exc:
                raise EmploymentTermStateError(str(exc)) from None
            except sqlite3.Error:
                raise EmploymentTermUnavailable("근로계약 DB 처리 실패. 데이터와 시스템 상태를 확인하세요.") from None

    @staticmethod
    def _employee(repo, branch, employee_id):
        employee_id = identifier(employee_id, "employee_id")
        employee = EmployeeRepository(repo.conn).get(branch, employee_id)
        if employee is None:
            raise EmploymentTermNotFound()
        return employee

    def _existing(self, repo, branch, term_id):
        term = repo.get(branch, identifier(term_id, "term_id"))
        if term is None:
            raise EmploymentTermNotFound()
        employee = self._employee(repo, branch, term.employee_id)
        return term, employee

    @staticmethod
    def _expect(before, expected):
        if not isinstance(expected, EmploymentTerm) or before != expected:
            raise EmploymentTermConflict()

    @staticmethod
    def _no_overlap(repo, branch, employee_id, data, *, exclude=None):
        if repo.overlaps(branch, employee_id, data.effective_from, data.effective_to,
                         exclude_term_id=exclude):
            raise EmploymentTermOverlap()

    @staticmethod
    def _no_final_payroll(repo, branch, employee_id, windows):
        if any(repo.has_final_payroll(branch, employee_id, start, end)
               for start, end in windows):
            raise EmploymentTermStateError("확정 급여 기간에 영향을 주는 계약 변경은 제한됩니다.")

    @staticmethod
    def _audit(repo, session):
        return AuditService(repo.conn, session.branch_id, AuditActor.admin(session.admin_id))

    @staticmethod
    def _new_term_id(expected_preview):
        if expected_preview is None:
            return str(uuid4())
        try:
            if not isinstance(expected_preview,ContractSchedulePreview):
                raise ValueError
            ident=str(UUID(expected_preview.next_term_id))
            if ident!=expected_preview.next_term_id:
                raise ValueError
            return ident
        except (ValueError,TypeError,AttributeError):
            raise EmploymentTermConflict() from None

    @staticmethod
    def _schedule_plan(repo,session,employee,replacements,*,operation,before,data,next_id,
                       preview,expected_preview):
        if schema_version(repo.conn)<9:
            if preview or expected_preview is not None:
                raise EmploymentTermUnavailable("일정 미리보기에는 v9 DB가 필요합니다.")
            return None,None,()
        sync=ScheduleSyncPolicy(repo.conn,session)
        plan=sync.plan(employee,replacements=replacements)
        result=ContractSchedulePreview(operation,employee.employee_id,next_id,before,data,plan)
        if preview:
            return sync,result,()
        if expected_preview is not None and (not isinstance(expected_preview,ContractSchedulePreview)
                                             or result!=expected_preview):
            raise EmploymentTermConflict()
        cancelled=sync.cancel_phase(plan)
        return sync,plan,cancelled

    @staticmethod
    def _finish_schedule(sync,plan,cancelled):
        if sync is not None:
            sync.create_phase(plan,cancelled)

    def get(self, term_id):
        with self._scope() as (repo, session):
            return self._existing(repo, session.branch_id, term_id)[0]

    def history(self, employee_id, *, limit=100, offset=0):
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 2**31-1:
            raise EmploymentTermValidationError("pagination", "조회 범위가 올바르지 않습니다.")
        with self._scope() as (repo, session):
            employee = self._employee(repo, session.branch_id, employee_id)
            return repo.history(session.branch_id, employee.employee_id, limit=limit, offset=offset)

    @staticmethod
    def _eligible_date(employee, day):
        return day >= employee.hired_on and (employee.resigned_on is None or day <= employee.resigned_on)

    @staticmethod
    def _validate_current(employee, term):
        if term is not None:
            try:
                normalize_term(term.as_input())
                if term.effective_from < employee.hired_on:
                    raise EmploymentTermValidationError("effective_from", "입사일과 근로계약 시작일을 확인하세요.")
            except EmploymentTermValidationError:
                raise EmploymentTermUnavailable("기존 근로계약 데이터의 관리자 검토가 필요합니다.") from None
        return term

    @classmethod
    def _applicable(cls, repo, branch, employee, day):
        if not cls._eligible_date(employee, day):
            return None
        return cls._validate_current(employee, repo.applicable(branch, employee.employee_id, day))

    def roster(self, *, keyword="", status=None, limit=50, offset=0,
               search_target="all", workplace=None, position=None,
               sort_by=None, descending=False):
        """Filter, resolve current contracts, order all matches, then paginate."""
        with self._scope() as (repo, session):
            options = dict(search_target=search_target, workplace=workplace, position=position)
            keyword = validate_search(keyword, status, limit, offset, **options,
                                      sort_by=sort_by, descending=descending)
            day = today_kst().isoformat()
            branch = session.branch_id
            items = []
            for page in employee_pages(EmployeeRepository(repo.conn), branch,
                    dict(keyword=keyword, status=status, **options), limit=limit,
                    offset=offset, all_matches=sort_by is not None):
                eligible = tuple(e.employee_id for e in page.items if self._eligible_date(e, day))
                terms, ambiguous = repo.applicable_many(branch, eligible, day)
                from app.repositories.assignment_repository import CardAssignmentRepository
                cards = CardAssignmentRepository(repo.conn).current_summaries(
                    branch, tuple(e.employee_id for e in page.items))
                for employee in page.items:
                    if employee.employee_id in ambiguous:
                        items.append(EmployeeRosterItem(employee, None, True, cards.get(employee.employee_id)))
                        continue
                    try:
                        term = self._validate_current(employee, terms.get(employee.employee_id))
                    except EmploymentTermUnavailable:
                        items.append(EmployeeRosterItem(employee, None, True, cards.get(employee.employee_id)))
                    else:
                        items.append(EmployeeRosterItem(employee, term, card=cards.get(employee.employee_id)))
            if sort_by is not None:
                items = order_items(items, sort_by, descending)[offset:offset + limit]
            return EmployeeRosterPage(day, tuple(items), page.total, limit, offset)

    def applicable(self, employee_id, on_date):
        """Resolve one contract for a business work date. Gaps return None."""
        with self._scope() as (repo, session):
            day = term_date(on_date, "on_date")
            employee = self._employee(repo, session.branch_id, employee_id)
            return self._applicable(repo, session.branch_id, employee, day)

    def overview(self, employee_id, *, limit=50, offset=0):
        """Read employee, history and today's applicable contract atomically.

        Preserve the history view when a legacy contract is invalid or
        ambiguous, but never display a guessed current wage.
        """
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 2**31-1:
            raise EmploymentTermValidationError("pagination", "조회 범위가 올바르지 않습니다.")
        with self._scope() as (repo, session):
            branch = session.branch_id
            employee = self._employee(repo, branch, employee_id)
            day = today_kst().isoformat()
            history = repo.history(branch, employee.employee_id, limit=limit, offset=offset)
            try:
                current = self._applicable(repo, branch, employee, day)
            except EmploymentTermUnavailable:
                return EmploymentTermOverview(employee, day, history, None, True, schema_version(repo.conn) >= 5, schema_version(repo.conn) >= 6, schema_version(repo.conn) >= 7, schema_version(repo.conn) >= 9)
            return EmploymentTermOverview(employee, day, history, current, False, schema_version(repo.conn) >= 5, schema_version(repo.conn) >= 6, schema_version(repo.conn) >= 7, schema_version(repo.conn) >= 9)

    def current(self, employee_id):
        """KST calendar date; independent of the host's local timezone."""
        return self.applicable(employee_id, today_kst().isoformat())

    def register(self, employee_id, data, *, expected_preview=None):
        return self._register(employee_id,data,preview=False,expected_preview=expected_preview)

    def preview_register(self,employee_id,data):
        return self._register(employee_id,data,preview=True,expected_preview=None)

    def _register(self,employee_id,data,*,preview,expected_preview):
        with self._scope(write=not preview) as (repo, session):
            branch = session.branch_id
            employee = self._employee(repo, branch, employee_id)
            data = normalize_term(data)
            validate_employee_period(employee, data)
            self._no_overlap(repo, branch, employee.employee_id, data)
            self._no_final_payroll(repo, branch, employee.employee_id,
                                   [(data.effective_from, data.effective_to)])
            term_id = self._new_term_id(expected_preview)
            if repo.get(branch,term_id) is not None:
                raise EmploymentTermConflict()
            sync,plan,cancelled=self._schedule_plan(repo,session,employee,
                {term_id:prospective_term(term_id,employee.employee_id,data)},
                operation="REGISTER",before=None,data=data,next_id=term_id,
                preview=preview,expected_preview=expected_preview)
            if preview:
                return plan
            with self._audit(repo, session).track("employment_terms", term_id, "CREATE", "근로계약 신규 등록"):
                result=repo.insert(branch, employee.employee_id, term_id, data)
            self._finish_schedule(sync,plan,cancelled)
            return result

    def update(self, term_id, data, *, expected,expected_preview=None):
        """Explicit correction, not a new condition version."""
        return self._update(term_id,data,expected=expected,preview=False,expected_preview=expected_preview)

    def preview_update(self,term_id,data,*,expected):
        return self._update(term_id,data,expected=expected,preview=True,expected_preview=None)

    def _update(self,term_id,data,*,expected,preview,expected_preview):
        with self._scope(write=not preview) as (repo, session):
            branch = session.branch_id
            before, employee = self._existing(repo, branch, term_id)
            self._expect(before, expected)
            data = normalize_term(data)
            if before.weekday_templates and not data.weekday_templates and not preview and expected_preview is None:
                raise EmploymentTermStateError("요일별 시간표 계약은 STEP 22 전용 편집 기능으로 변경하세요.")
            validate_employee_period(employee, data)
            if before.as_input() == data and not preview and expected_preview is None:
                return before
            self._no_overlap(repo, branch, employee.employee_id, data, exclude=before.term_id)
            self._no_final_payroll(repo, branch, employee.employee_id, affected_windows(before, data))
            sync,plan,cancelled=self._schedule_plan(repo,session,employee,
                {before.term_id:prospective_term(before.term_id,employee.employee_id,data)},
                operation="UPDATE",before=before,data=data,next_id=before.term_id,
                preview=preview,expected_preview=expected_preview)
            if preview:
                return plan
            if before.as_input()==data:
                self._finish_schedule(sync,plan,cancelled)
                return before
            with self._audit(repo, session).track("employment_terms", before.term_id, "UPDATE", "근로계약 정보 정정"):
                result=repo.update(branch, before.term_id, data, expected=before)
            self._finish_schedule(sync,plan,cancelled)
            return result

    def change(self, term_id, data, *, expected,expected_preview=None):
        """Split an existing interval at the new conditions' effective date.

        Maintain its original end; use renew() for a new contract period.
        """
        return self._successor(term_id, data, expected=expected, renewal=False,preview=False,expected_preview=expected_preview)

    def renew(self, term_id, data, *, expected,expected_preview=None):
        """Create a new term following the latest term; never overwrite history.

        If the old term extends into the new term, close it at the new start.
        If the old term already ended, leave it unchanged (a gap is allowed).
        """
        return self._successor(term_id, data, expected=expected, renewal=True,preview=False,expected_preview=expected_preview)

    def preview_change(self,term_id,data,*,expected):
        return self._successor(term_id,data,expected=expected,renewal=False,preview=True,expected_preview=None)

    def preview_renew(self,term_id,data,*,expected):
        return self._successor(term_id,data,expected=expected,renewal=True,preview=True,expected_preview=None)

    def _successor(self, term_id, data, *, expected, renewal,preview,expected_preview):
        with self._scope(write=not preview) as (repo, session):
            branch = session.branch_id
            before, employee = self._existing(repo, branch, term_id)
            self._expect(before, expected)
            data = normalize_term(data)
            if before.weekday_templates and not data.weekday_templates and not preview and expected_preview is None:
                raise EmploymentTermStateError("요일별 시간표 계약은 STEP 22 전용 편집 기능으로 변경하세요.")
            validate_employee_period(employee, data)
            if data.effective_from <= before.effective_from:
                raise EmploymentTermValidationError("effective_from", "새 계약 시작일은 기존 계약 시작일보다 늦어야 합니다.")
            if renewal:
                # A scheduled future term must be handled first, not
                # accidentally bypassed when renewing an older contract.
                if repo.latest(branch, employee.employee_id) != before:
                    raise EmploymentTermStateError("가장 최근 계약을 선택하여 갱신하세요.")
            else:
                if before.effective_to is not None and data.effective_from >= before.effective_to:
                    raise EmploymentTermValidationError("effective_from", "변경 시작일은 기존 계약 기간 안에 있어야 합니다.")
                if data.effective_to != before.effective_to:
                    raise EmploymentTermValidationError("effective_to", "조건 변경은 기존 종료일을 유지하세요. 새 계약 기간은 갱신을 사용하세요.")
            close = before.effective_to is None or data.effective_from < before.effective_to
            self._no_overlap(repo, branch, employee.employee_id, data, exclude=before.term_id)
            windows = [(data.effective_from, data.effective_to)]
            # The old term may also lose coverage beyond the new term's end.
            shortened = replace(before.as_input(), effective_to=data.effective_from,
                                variable_shifts=tuple(s for s in before.variable_shifts
                                                      if s.work_date < data.effective_from)) if close else None
            if shortened is not None:
                windows.extend(affected_windows(before, shortened))
            self._no_final_payroll(repo, branch, employee.employee_id, windows)
            new_id = self._new_term_id(expected_preview)
            if repo.get(branch,new_id) is not None:
                raise EmploymentTermConflict()
            replacements={new_id:prospective_term(new_id,employee.employee_id,data)}
            if shortened is not None:
                replacements[before.term_id]=prospective_term(before.term_id,employee.employee_id,shortened)
            sync,plan,cancelled=self._schedule_plan(repo,session,employee,replacements,
                operation="RENEW" if renewal else "CHANGE",before=before,data=data,next_id=new_id,
                preview=preview,expected_preview=expected_preview)
            if preview:
                return plan
            audit = self._audit(repo, session)
            reason = "근로계약 갱신" if renewal else "근로계약 조건 변경"
            if shortened is not None:
                with audit.track("employment_terms", before.term_id, "UPDATE", reason + " (이전 계약 종료)"):
                    repo.update(branch, before.term_id, shortened, expected=before)
            with audit.track("employment_terms", new_id, "CREATE", reason):
                result=repo.insert(branch, employee.employee_id, new_id, data)
            self._finish_schedule(sync,plan,cancelled)
            return result
