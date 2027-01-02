"""Authenticated public preview/apply API for STEP 22-A PART 3."""
from contextlib import contextmanager
import sqlite3
from app.database.schema_versions import supports_attendance_schema,schema_version
from app.models.auth import ADMIN,SUPER_ADMIN,SessionRequired
from app.models.schedule_plan import SchedulePlan
from app.models.work_schedule import WorkScheduleConflict,WorkScheduleNotFound,WorkScheduleUnavailable
from app.repositories.employee_repository import EmployeeRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.schedule_sync_policy import ScheduleSyncPolicy
from app.services.schedule_generation_policy import date_range

class ScheduleGenerationService:
    def __init__(self,access):
        if not isinstance(access,AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access=access

    @contextmanager
    def _scope(self,write=False):
        with self._access.authorized_connection(write=write) as (conn,session):
            try:
                if (session.role not in (ADMIN,SUPER_ADMIN) or schema_version(conn) not in (9, 10, 11, 12)
                        or not supports_attendance_schema(conn)):
                    raise WorkScheduleUnavailable("근무 일정 관리에는 v9~v12 DB가 필요합니다.")
                yield ScheduleSyncPolicy(conn,session),EmployeeRepository(conn),session
            except sqlite3.Error:
                raise WorkScheduleUnavailable("근무 일정 DB 처리 실패. 데이터와 시스템 상태를 확인하세요.") from None

    @staticmethod
    def _employee(repo,session,employee_id):
        if not isinstance(employee_id,str) or not employee_id or len(employee_id)>128:
            raise WorkScheduleNotFound("직원을 찾을 수 없습니다.")
        employee=repo.get(session.branch_id,employee_id)
        if employee is None:
            raise WorkScheduleNotFound("직원을 찾을 수 없습니다.")
        return employee

    def targets(self,start_date,end_date):
        """All visible employees whose employment dates intersect the requested period.
        The caller previews/applies each independently; never trusts a GUI branch ID.
        """
        with self._scope() as (sync,repo,session):
            date_range(start_date,end_date)
            # Stable read transaction and complete pagination including former staff
            # if the requested range actually intersects employment.
            results=[]
            offset=0
            while True:
                page=repo.search(session.branch_id,limit=500,offset=offset)
                results.extend((e.employee_id,e.employee_code,e.name) for e in page.items
                    if e.hired_on<=end_date and (e.resigned_on is None or e.resigned_on>=start_date))
                offset+=len(page.items)
                if offset>=page.total or not page.items:
                    break
            return tuple(results)

    def preview(self,employee_id,start_date,end_date):
        with self._scope() as (sync,repo,session):
            employee=self._employee(repo,session,employee_id)
            return sync.plan(employee,start_date=start_date,end_date=end_date)

    def apply(self,employee_id,start_date,end_date,*,expected):
        with self._scope(write=True) as (sync,repo,session):
            employee=self._employee(repo,session,employee_id)
            actual=sync.plan(employee,start_date=start_date,end_date=end_date)
            if not isinstance(expected,SchedulePlan) or expected!=actual:
                raise WorkScheduleConflict("미리보기 이후 데이터가 변경되었습니다. 다시 확인하세요.")
            return sync.apply(actual)
