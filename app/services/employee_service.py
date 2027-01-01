"""STEP 19.3: branch-scoped employee administration, independent of GUI."""
from contextlib import contextmanager
import sqlite3
from uuid import uuid4

from app.database.schema_versions import EMPLOYEE_SCHEMA_VERSIONS, PROFILE_SCHEMA_VERSIONS
from app.database.schema_versions import schema_version, employee_schema_complete, profile_schema_complete
from app.models.audit import AuditActor
from app.models.auth import ADMIN, SUPER_ADMIN, SessionRequired
from app.models.work_schedule import WorkScheduleError
from app.services.schedule_sync_policy import ScheduleSyncPolicy
from app.models.employee import (
    DuplicateEmployeeCode, EmployeeConflict, EmployeeNotFound,
    EmployeeStateError, EmployeeUnavailable, EmployeeValidationError,
)
from app.repositories.employee_repository import EmployeeRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.audit_service import AuditService
from app.services.employee_policy import normalize_employee, text, validate_search


class EmployeeService:
    """Only authenticated admins may access the branch bound to their session.

    DB path/branch/admin ID are not user-supplied operation arguments. The
    repository has legacy RFID reads, but administrative operations use v3.
    """

    def __init__(self, access: AdminSessionAccess, *, require_profile=False):
        if not isinstance(access, AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access = access
        self._require_profile = require_profile

    @contextmanager
    def _scope(self, *, write=False):
        with self._access.authorized_connection(write=write) as (conn, session):
            if session.role not in (ADMIN, SUPER_ADMIN) or schema_version(conn) not in EMPLOYEE_SCHEMA_VERSIONS or not employee_schema_complete(conn):
                raise EmployeeUnavailable("직원 관리 DB 마이그레이션(v3)이 필요합니다.")
            if (self._require_profile or schema_version(conn) in PROFILE_SCHEMA_VERSIONS) and (schema_version(conn) not in PROFILE_SCHEMA_VERSIONS or not profile_schema_complete(conn)):
                raise EmployeeUnavailable("직원 관리 DB 마이그레이션(v4)이 필요합니다.")
            try:
                yield EmployeeRepository(conn), session
            except WorkScheduleError as exc:
                raise EmployeeStateError(str(exc)) from None
            except sqlite3.Error:
                # Constraint failures / storage failures do not leak SQL or PII.
                raise EmployeeUnavailable("직원 DB 처리 실패. 데이터와 시스템 상태를 확인하세요.") from None

    def branch_info(self):
        """Current authenticated work branch, not a caller-selected destination."""
        with self._scope() as (repo, session):
            row = repo.conn.execute(
                "SELECT branch_code,name FROM branches WHERE branch_id=?",
                (session.branch_id,)).fetchone()
            if row is None:
                raise EmployeeUnavailable("소속 지점을 확인할 수 없습니다.")
            return row["branch_code"], row["name"]

    def get(self, employee_id):
        with self._scope() as (repo, session):
            employee = repo.get(session.branch_id, text(employee_id, "employee_id", 128))
            if employee is None:
                raise EmployeeNotFound()
            return employee

    def get_by_code(self, employee_code):
        with self._scope() as (repo, session):
            code = text(employee_code, "employee_code", 64)
            employee = repo.get_by_code(session.branch_id, code)
            if employee is None:
                raise EmployeeNotFound()
            return employee

    def search(self, *, keyword="", status=None, limit=100, offset=0,
               search_target="all", workplace=None, position=None,
               sort_by=None, descending=False):
        from app.models.employee import EmployeePage
        from app.models.employee_roster import EmployeeRosterItem
        from app.services.employee_roster_order import employee_pages, order_items
        with self._scope() as (repo, session):
            options = dict(search_target=search_target, workplace=workplace, position=position)
            keyword = validate_search(keyword, status, limit, offset, **options,
                                      sort_by=sort_by, descending=descending)
            pages = employee_pages(repo, session.branch_id, dict(keyword=keyword, status=status, **options),
                                   limit=limit, offset=offset, all_matches=sort_by is not None)
            if sort_by is None:
                return next(pages)
            items = []
            for page in pages:
                items.extend(EmployeeRosterItem(e, None) for e in page.items)
            ordered = order_items(items, sort_by, descending)[offset:offset + limit]
            return EmployeePage(tuple(i.employee for i in ordered), page.total, limit, offset)

    def register(self, data, *, card=None):
        with self._scope(write=True) as (repo, session):
            data = normalize_employee(data)
            branch = session.branch_id
            if not repo.profile and data.workplace_code is not None:
                raise EmployeeUnavailable("직원 관리 DB 마이그레이션(v4)이 필요합니다.")
            if repo.profile and data.workplace_code is None:
                raise EmployeeValidationError("workplace_code", "소속 지점을 선택하세요.")
            if repo.get_by_code(branch, data.employee_code, include_deleted=True) is not None:
                raise DuplicateEmployeeCode()
            employee_id = str(uuid4())
            audit = AuditService(repo.conn, branch, AuditActor.admin(session.admin_id))
            # Fixed reasons, never copy arbitrary employee input into audit text.
            with audit.track("employees", employee_id, "CREATE", "직원 신규 등록"):
                result = repo.insert(branch, employee_id, data)
            if card is not None:
                from app.services.rfid_card_service import RfidCardService
                RfidCardService(self._access)._enroll_card_in_scope(repo.conn,session,repo,result,card)
            return result

    @staticmethod
    def _check_substitutions(repo, session, employee_id):
        # Inactivation can strand active links: a later cancellation requires
        # the original employee to be active. Keep past history untouched.
        if schema_version(repo.conn)<10:
            return
        sync = ScheduleSyncPolicy(repo.conn,session)
        from app.services.schedule_generation_policy import day_epoch
        linked = repo.conn.execute("""SELECT r.work_date FROM work_schedule_substitutions l
            JOIN work_schedules o ON o.schedule_id=l.original_schedule_id
            JOIN work_schedules r ON r.schedule_id=l.replacement_schedule_id
            JOIN employees e ON e.employee_id=o.employee_id
            WHERE l.status='ACTIVE' AND e.branch_id=? AND ? IN (o.employee_id,r.employee_id)
            AND o.end_at>? ORDER BY r.start_at LIMIT 1""",
            (session.branch_id,employee_id,day_epoch(sync.today))).fetchone()
        if linked:
            raise EmployeeStateError(f"{linked[0]}에 대타 배정이 있습니다. 대타근무 관리에서 먼저 교체하거나 취소하세요.")

    def update(self, employee_id, data, *, expected_revision):
        with self._scope(write=True) as (repo, session):
            employee_id = text(employee_id, "employee_id", 128)
            if type(expected_revision) is not int or expected_revision < 1:
                raise EmployeeValidationError("revision", "직원 정보의 버전을 확인하세요.")
            branch = session.branch_id
            before = repo.get(branch, employee_id)
            if before is None:
                raise EmployeeNotFound()
            if before.revision != expected_revision:
                raise EmployeeConflict()
            data = normalize_employee(data, legacy_position=before.position)
            if not repo.profile and data.workplace_code is not None:
                raise EmployeeUnavailable("직원 관리 DB 마이그레이션(v4)이 필요합니다.")
            if repo.profile and before.workplace_code is not None and data.workplace_code is None:
                raise EmployeeValidationError("workplace_code", "소속 지점을 선택하세요.")
            duplicate = repo.get_by_code(branch, data.employee_code, include_deleted=True)
            if duplicate is not None and duplicate.employee_id != employee_id:
                raise DuplicateEmployeeCode()
            if before.as_input() == data:
                return before
            if data.status != "ACTIVE" and data.status != before.status:
                self._check_substitutions(repo,session,employee_id)
            if ((data.status != "ACTIVE" and data.status != before.status)
                    or data.hired_on != before.hired_on or data.resigned_on != before.resigned_on):
                if repo.has_open_attendance(branch, employee_id):
                    raise EmployeeStateError("미종료 근무 기록을 먼저 처리하세요.")
            if data.status == "RESIGNED" and repo.has_active_assignment(branch, employee_id):
                raise EmployeeStateError("퇴직 처리 전 RFID 카드 할당을 회수하세요.")
            if data.hired_on != before.hired_on or data.resigned_on != before.resigned_on:
                earliest, latest = repo.attendance_date_range(branch, employee_id)
                if ((earliest is not None and data.hired_on > earliest) or
                        (latest is not None and data.resigned_on is not None and data.resigned_on < latest)):
                    raise EmployeeStateError("기존 출퇴근 기록을 제외하는 입사일·퇴직일로 변경할 수 없습니다.")
            if schema_version(repo.conn)>=9 and (data.hired_on!=before.hired_on or data.resigned_on!=before.resigned_on):
                sync=ScheduleSyncPolicy(repo.conn,session)
                plan=sync.retirement_plan(before,hired_on=data.hired_on,resigned_on=data.resigned_on)
                sync.cancel_phase(plan)
            audit = AuditService(repo.conn, branch, AuditActor.admin(session.admin_id))
            reason = ("직원 재직 상태 변경" if data.status != before.status
                      else "직원 기본 정보 수정")
            with audit.track("employees", employee_id, "UPDATE", reason):
                result = repo.update(branch, employee_id, data, expected_revision=expected_revision)
            return result

    def delete(self, employee_id, *, expected_revision):
        """Logical deletion only. Preserve contracts, pay and attendance history."""
        with self._scope(write=True) as (repo, session):
            if not repo.profile:
                raise EmployeeUnavailable("직원 관리 DB 마이그레이션(v4)이 필요합니다.")
            employee_id = text(employee_id, "employee_id", 128)
            if type(expected_revision) is not int or expected_revision < 1:
                raise EmployeeValidationError("revision", "직원 정보의 버전을 확인하세요.")
            employee = repo.get(session.branch_id, employee_id)
            if employee is None:
                raise EmployeeNotFound()
            if employee.revision != expected_revision:
                raise EmployeeConflict()
            self._check_substitutions(repo,session,employee_id)
            if repo.has_open_attendance(session.branch_id, employee_id):
                raise EmployeeStateError("미종료 근무 기록을 먼저 처리하세요.")
            if repo.has_active_assignment(session.branch_id, employee_id):
                raise EmployeeStateError("삭제 전 RFID 카드 할당을 회수하세요.")
            if schema_version(repo.conn)>=9:
                sync=ScheduleSyncPolicy(repo.conn,session)
                plan=sync.retirement_plan(employee,hired_on=employee.hired_on,
                                          resigned_on=employee.resigned_on,deleting=True)
                sync.cancel_phase(plan)
            audit = AuditService(repo.conn, session.branch_id, AuditActor.admin(session.admin_id))
            with audit.track("employees", employee_id, "UPDATE", "직원 논리적 삭제"):
                repo.soft_delete(session.branch_id, employee_id,
                                 expected_revision=expected_revision, admin_id=session.admin_id)
