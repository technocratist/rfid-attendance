"""STEP 21 PART 1: authenticated read-only attendance queries for admin UIs."""
from contextlib import contextmanager
from dataclasses import fields
import sqlite3

from app.database.schema_versions import ATTENDANCE_QUERY_SCHEMA_VERSIONS
from app.database.schema_versions import schema_version, supports_attendance_schema
from app.infrastructure.system_clock import capture_clock, local_datetime
from app.models.auth import ADMIN, SUPER_ADMIN, SessionRequired
from app.models.employee import WORKPLACES
from app.models.attendance_query import (
    AttendanceQueryCriteria, AttendanceEventCriteria, AttendanceStatus, STATUS_LABELS,
    AttendanceStatistics, EmployeeAttendanceStatistics, AttendanceRecordView, AttendanceRecordPage, AttendanceEmployeeScope,
    AttendanceEventView, AttendanceEventPage, AttendanceEventDetail, AttendanceEventReviewView,
    AttendanceQueryUnavailable, AttendanceQueryValidationError, AttendanceQueryNotFound,
    AttendanceQueryPermissionDenied,
)
from app.repositories.attendance_query_repository import AttendanceQueryRepository
from app.repositories.attendance_event_query_repository import AttendanceEventQueryRepository
from app.repositories.settings_repository import SettingsRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.attendance_query_policy import (validate_records, validate_events, validate_id,
    timestamp_text, check_out_text, duration_text, public_reason)


def _statistics(row):
    return AttendanceStatistics(**{f.name:row[f.name] for f in fields(AttendanceStatistics)})


def _record(row):
    status = AttendanceStatus(row["query_status"])
    check_in = timestamp_text(row["check_in_at"])
    return AttendanceRecordView(
        record_id=row["record_id"],branch_id=row["branch_id"],branch_code=row["branch_code"],
        employee_id=row["employee_id"],employee_code=row["employee_code"],employee_name=row["employee_name"],
        workplace_code=row["workplace_code"],workplace_name=WORKPLACES.get(row["workplace_code"]),
        employee_status=row["employee_status"],employee_deleted=bool(row["employee_deleted"]),
        work_date=row["work_date"],check_in_at=row["check_in_at"],check_out_at=row["check_out_at"],
        check_in_text=check_in[11:] if check_in!="—" else "—",
        check_out_text=check_out_text(row["check_out_at"],row["check_in_at"]),
        gross_seconds=row["gross_seconds"],break_seconds=row["break_seconds"],
        break_count=row["break_count"],untimed_breaks=row["untimed_breaks"],worked_seconds=row["worked_seconds"],
        gross_text=duration_text(row["gross_seconds"]),break_text=duration_text(row["break_seconds"]),
        worked_text=duration_text(row["worked_seconds"]),persisted_status=row["persisted_status"],
        status=status,status_label=STATUS_LABELS[status],status_reason=row["status_reason"],
        stored_review_reason=public_reason(row["review_reason"]),confirmed_at=row["confirmed_at"],
        confirmed_by=row["confirmed_by"],confirmed=row["confirmed_at"] is not None,
        check_in_event_id=row["check_in_event_id"],check_out_event_id=row["check_out_event_id"],
        check_in_clock_quality=row["check_in_clock_quality"],check_out_clock_quality=row["check_out_clock_quality"],
        review_history_count=row["review_history_count"],revision=row["revision"])


def _event(row):
    values = {f.name:row[f.name] for f in fields(AttendanceEventView) if f.name!="tagged_text"}
    values.update(tagged_text=timestamp_text(row["tagged_at"]),reason=public_reason(row["reason"]),
                  employee_deleted=bool(row["employee_deleted"]))
    return AttendanceEventView(**values)


class AttendanceQueryService:
    def __init__(self, access: AdminSessionAccess, *, now=None):
        if not isinstance(access,AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access = access
        self._now = now if now is not None else lambda:capture_clock()[0]

    @contextmanager
    def _scope(self):
        # AuthService validates the exact session on the same read connection
        # and revalidates after closing the read snapshot. No caller DB/branch.
        with self._access.authorized_connection(write=False) as (conn,session):
            if session.role not in (ADMIN,SUPER_ADMIN):
                raise AttendanceQueryPermissionDenied()
            try:
                if schema_version(conn) not in ATTENDANCE_QUERY_SCHEMA_VERSIONS or not supports_attendance_schema(conn):
                    raise AttendanceQueryUnavailable("출퇴근 조회에는 SQLite v8 이상 스키마가 필요합니다.")
                branch = conn.execute("SELECT timezone FROM branches WHERE branch_id=?",
                                      (session.branch_id,)).fetchone()
                if branch is None or branch[0]!="Asia/Seoul":
                    raise AttendanceQueryUnavailable("지점 시간대 설정을 확인하세요.")
                yield (AttendanceQueryRepository(conn),AttendanceEventQueryRepository(conn),session)
            except (sqlite3.Error,OSError,RuntimeError,ValueError,TypeError,OverflowError):
                raise AttendanceQueryUnavailable("출퇴근 조회 DB 또는 설정을 확인하세요.") from None

    def _clock(self, repo):
        as_of = self._now()
        if type(as_of) is not int or as_of < 0:
            raise AttendanceQueryUnavailable("시스템 시각을 확인하세요.")
        local_datetime(as_of)
        maximum = SettingsRepository(repo.conn).positive_int("review_session_max_seconds")
        # SQLite parameters must be signed int64.
        if maximum > 2**63-1:
            raise AttendanceQueryUnavailable("장시간 근무 기준 설정을 확인하세요.")
        return as_of,maximum

    @staticmethod
    def _employee(repo,session,employee_id):
        if employee_id is None:
            return None
        row = repo.employee_identity(session.branch_id,employee_id)
        if row is None:
            raise AttendanceQueryNotFound()
        return AttendanceEmployeeScope(row["employee_id"],row["employee_code"],
            row["employee_name"],row["workplace_code"],row["status"],bool(row["deleted"]))

    def employee_scope(self, employee_id):
        """Validate exact identity even when the employee has no attendance yet."""
        with self._scope() as (repo,_events,session):
            return self._employee(repo,session,validate_id(employee_id,"employee_id"))

    def search(self, criteria=AttendanceQueryCriteria()):
        """One snapshot: sorted page and full-filter statistics."""
        with self._scope() as (repo,_events,session):
            query = validate_records(criteria)
            employee = self._employee(repo,session,query.employee_id)
            as_of,maximum = self._clock(repo)
            rows,stats = repo.page(session.branch_id,query,as_of,maximum)
            filtered = _statistics(stats)
            lifetime = None
            if employee is not None:
                # Same authorized read snapshot and classification clock. No pagination
                # or date/status/name filters in lifetime; reuse full-filter stats when identical.
                restricted = (query.keyword or query.employee_name or query.employee_code
                    or query.workplace_code is not None or query.start_date is not None
                    or query.end_date is not None or query.status is not None)
                lifetime = (_statistics(repo.statistics(session.branch_id,
                    AttendanceQueryCriteria(employee_id=employee.employee_id),as_of,maximum))
                    if restricted else filtered)
            items = tuple(_record(row) for row in rows)
            if schema_version(repo.conn) in (11, 12):
                from app.services.attendance_tolerance import annotate_records
                items = annotate_records(repo.conn,session.branch_id,items)
            return AttendanceRecordPage(items,filtered,
                                        query.limit,query.offset,as_of,employee,lifetime)

    def statistics_by_employee(self, criteria=AttendanceQueryCriteria()):
        """Group the full filter (ignores pagination), not the visible rows."""
        with self._scope() as (repo,_events,session):
            query = validate_records(criteria)
            self._employee(repo,session,query.employee_id)
            as_of,maximum = self._clock(repo)
            return tuple(EmployeeAttendanceStatistics(row["employee_id"],row["employee_code"],
                 row["employee_name"],row["workplace_code"],_statistics(row))
                for row in repo.by_employee(session.branch_id,query,as_of,maximum))

    def events(self, criteria=AttendanceEventCriteria()):
        with self._scope() as (repo,events,session):
            query = validate_events(criteria)
            self._employee(repo,session,query.employee_id)
            if query.record_id is not None and not repo.record_exists(session.branch_id,query.record_id):
                raise AttendanceQueryNotFound()
            rows,total = events.page(session.branch_id,query)
            return AttendanceEventPage(tuple(_event(row) for row in rows),total,query.limit,query.offset)

    def event_detail(self,event_id,*,reveal_uid=False):
        with self._scope() as (repo,events,session):
            ident = validate_id(event_id,"event_id")
            if type(reveal_uid) is not bool:
                raise AttendanceQueryValidationError("reveal_uid","UID 조회 조건을 확인하세요.")
            if reveal_uid and session.role!=SUPER_ADMIN:
                # Domain denial, not session invalidation. General admin remains logged in.
                raise AttendanceQueryPermissionDenied()
            row = events.detail(session.branch_id,ident)
            if row is None:
                raise AttendanceQueryNotFound()
            linked = events.linked_records(session.branch_id,ident)
            related_records = ()
            if linked:
                as_of,maximum = self._clock(repo)
                related_records = tuple(_record(r) for r in repo.for_event(
                    session.branch_id,ident,AttendanceQueryCriteria(limit=100),as_of,maximum))
            reviews = tuple(AttendanceEventReviewView(r["review_id"],r["record_id"],
                 r["resolution"],r["created_at"],timestamp_text(r["created_at"]))
                for r in events.review_history(session.branch_id,ident))
            raw = events.raw_uid(session.branch_id,ident) if reveal_uid else None
            return AttendanceEventDetail(_event(row),linked,reveal_uid,
                raw["raw_uid"] if raw is not None else None,
                raw["normalized_uid"] if raw is not None else None,related_records,reviews)
