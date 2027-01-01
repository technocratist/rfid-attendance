"""STEP 20.2: authenticated branch-scoped RFID card administration.

No GUI or HID access, no attendance mutation, no autonomous transaction.
All mutation+audit pairs are atomic on the issued admin session's connection.
"""
from contextlib import contextmanager
from dataclasses import replace
import sqlite3
from uuid import uuid4

from app.database.schema_versions import PROFILE_SCHEMA_VERSIONS
from app.database.schema_versions import card_schema_complete, profile_schema_complete, schema_version, supports_attendance_schema
from app.infrastructure.system_clock import capture_clock, local_datetime
from app.models.audit import AuditActor
from app.models.auth import ADMIN, SUPER_ADMIN, SessionRequired
from app.models.rfid_card import (
    RfidCard, RfidCardNotFound, RfidCardConflict, RfidCardUnavailable,
    CardStateError, CardAssignmentError, DuplicateCardUID, DuplicateCardNumber,
    LIVE_CARD_STATUSES, INCIDENT_STATUSES, AssignmentTarget, RfidCardValidationError,
    CardIncident, CardIncidentTarget, RfidCardPermissionDenied, mask_uid,
)
from app.repositories.card_repository import RfidCardRepository
from app.repositories.card_incident_repository import CardIncidentRepository
from app.repositories.assignment_repository import CardAssignmentRepository
from app.repositories.employee_repository import EmployeeRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.audit_service import AuditService
from app.services.rfid_card_policy import (registration, text, uid_value, status_value, pagination,
    registry_filters, employment_block_reason)


_UNSPECIFIED = object()


class RfidCardService:
    def __init__(self, access: AdminSessionAccess):
        if not isinstance(access, AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access = access

    @contextmanager
    def _scope(self, *, write=False):
        with self._access.authorized_connection(write=write) as (conn, session):
            try:
                if (session.role not in (ADMIN,SUPER_ADMIN) or schema_version(conn) not in PROFILE_SCHEMA_VERSIONS
                        or not profile_schema_complete(conn) or not supports_attendance_schema(conn)
                        or not card_schema_complete(conn)):
                    raise RfidCardUnavailable("RFID 카드 관리 DB 구조 또는 버전을 확인하세요.")
                yield (RfidCardRepository(conn), CardAssignmentRepository(conn),
                       EmployeeRepository(conn), session)
            except sqlite3.Error:
                raise RfidCardUnavailable("RFID 카드 DB 처리 실패. 데이터와 시스템 상태를 확인하세요.") from None

    @staticmethod
    def _card(cards, branch, card_id):
        card = cards.get(branch,text(card_id,"card_id",128))
        if card is None:
            raise RfidCardNotFound()
        return card

    @staticmethod
    def _present(card, session):
        # The UID is immutable; redact only the returned snapshot, not stored data.
        return card if session.role == SUPER_ADMIN else replace(card, uid=mask_uid(card.uid))

    @staticmethod
    def _require_full_uid(session):
        if session.role != SUPER_ADMIN:
            raise RfidCardPermissionDenied()

    def _expect(self, card, expected, session):
        if not isinstance(expected,RfidCard) or self._present(card, session) != expected:
            raise RfidCardConflict()

    @staticmethod
    def _audit(cards, session):
        return AuditService(cards.conn,session.branch_id,AuditActor.admin(session.admin_id))

    @staticmethod
    def _now():
        at,_ = capture_clock()
        if type(at) is not int or at < 0:
            raise CardAssignmentError("시스템 시각을 확인하세요.")
        try:
            stamp = local_datetime(at)
        except (ValueError,OverflowError,OSError):
            raise CardAssignmentError("시스템 시각을 확인하세요.") from None
        return at,stamp.date().isoformat()

    @staticmethod
    def _employee(employees, branch, employee_id, today, *, allow_open=False):
        employee = employees.get(branch,text(employee_id,"employee_id",128))
        if employee is None:
            raise CardAssignmentError("할당할 직원을 찾을 수 없습니다.")
        blocked=employment_block_reason(employee,today)
        if blocked is not None:
            raise CardAssignmentError(blocked)
        if not allow_open and employees.has_open_attendance(branch,employee.employee_id):
            raise CardAssignmentError("미종료 근무 기록을 먼저 처리하세요.")
        return employee

    def branch_info(self):
        """Same trusted attendance DB branch as EmployeeService."""
        with self._scope() as (cards,_assignments,_employees,session):
            row = cards.conn.execute("SELECT branch_code,name FROM branches WHERE branch_id=?",
                                     (session.branch_id,)).fetchone()
            if row is None:
                raise RfidCardUnavailable("소속 지점을 확인할 수 없습니다.")
            return row["branch_code"],row["name"]

    def get(self, card_id):
        with self._scope() as (cards,_assignments,_employees,session):
            return self._present(self._card(cards,session.branch_id,card_id),session)

    def uid_for_copy(self, card_id):
        """Reauthorize immediately before returning the full UID for clipboard use."""
        with self._scope() as (cards,_assignments,_employees,session):
            self._require_full_uid(session)
            return self._card(cards,session.branch_id,card_id).uid

    def get_by_uid(self, uid):
        with self._scope() as (cards,_assignments,_employees,session):
            self._require_full_uid(session)
            card=cards.by_uid(session.branch_id,uid_value(uid))
            if card is None:
                raise RfidCardNotFound()
            return card

    def get_by_number(self, card_number):
        """Include historical LOST/RETIRED cards sharing a sticker number."""
        with self._scope() as (cards,_assignments,_employees,session):
            return tuple(self._present(card,session) for card in cards.by_number(
                session.branch_id,text(card_number,"card_number",64)))

    def search(self, *, keyword="", status=None, assigned=None, workplace=None,
               sort_by="number", descending=False, limit=100, offset=0):
        with self._scope() as (cards,_assignments,_employees,session):
            keyword=registry_filters(keyword,status,assigned,limit,offset)
            from app.models.employee import WORKPLACES
            from app.models.rfid_card import RfidCardValidationError
            if workplace is not None and (not isinstance(workplace,str) or workplace not in (*WORKPLACES,"")):
                raise RfidCardValidationError("workplace", "소속 지점을 선택하세요.")
            if (not isinstance(sort_by,str) or sort_by not in cards.REGISTRY_SORTS
                    or type(descending) is not bool):
                raise RfidCardValidationError("sort_by", "유효한 정렬 기준을 선택하세요.")
            reveal = session.role == SUPER_ADMIN
            if sort_by == "uid":
                self._require_full_uid(session)
            result = cards.registry(session.branch_id,keyword=keyword,status=status,
                                  assigned=assigned,workplace=workplace,sort_by=sort_by,
                                  descending=descending,limit=limit,offset=offset,include_uid=reveal)
            return replace(result, uid_visible=reveal, items=tuple(
                replace(item, card=self._present(item.card, session)) for item in result.items))

    def assignment_employees(self, *, keyword="", limit=50, offset=0):
        """Search by name/code within the logged-in branch, with current card."""
        with self._scope() as (_cards,assignments,_employees,session):
            pagination(limit,offset)
            keyword=text(keyword,"keyword",128,optional=True)
            _,today=self._now()
            return assignments.employee_candidates(session.branch_id,keyword=keyword,
                limit=limit,offset=offset,today=today)

    def assignment_target(self, card_id):
        """Load current assignment and holder atomically from one read snapshot."""
        with self._scope() as (cards,assignments,employees,session):
            return self._assignment_target(cards,assignments,employees,session,card_id)

    def _assignment_target(self,cards,assignments,employees,session,card_id):
        branch=session.branch_id
        card=self._card(cards,branch,card_id)
        current=assignments.current_for_card(branch,card.card_id)
        if current is None:
            return AssignmentTarget(self._present(card,session),None,None,None,None,None,False)
        employee=employees.get(branch,current.employee_id)
        admin=cards.conn.execute("SELECT username,display_name FROM admin_users WHERE admin_id=?",
                                 (current.assigned_by,)).fetchone()
        admin_label=(f"{admin['display_name']} ({admin['username']})" if admin else current.assigned_by)
        return AssignmentTarget(self._present(card,session),current,
            employee.employee_code if employee else None,
            employee.name if employee else None,
            employee.workplace_code if employee else None,
            admin_label,employees.has_open_attendance(branch,current.employee_id))

    def current_assignment(self, card_id):
        with self._scope() as (cards,assignments,_employees,session):
            card=self._card(cards,session.branch_id,card_id)
            return assignments.current_for_card(session.branch_id,card.card_id)

    def current_for_employee(self, employee_id):
        with self._scope() as (_cards,assignments,employees,session):
            employee_id=text(employee_id,"employee_id",128)
            if employees.get(session.branch_id,employee_id) is None:
                raise CardAssignmentError("직원을 찾을 수 없습니다.")
            return assignments.current_for_employee(session.branch_id,employee_id)

    def history(self, *, card_id=None, employee_id=None, limit=100, offset=0):
        """History includes returned assignments of logically deleted staff.

        Branch scope is enforced even for historical data. No caller-selected DB.
        """
        with self._scope() as (cards,assignments,_employees,session):
            branch=session.branch_id
            pagination(limit,offset)
            if card_id is None and employee_id is None:
                raise CardAssignmentError("카드 또는 직원을 지정하세요.")
            if card_id is not None:
                card_id=self._card(cards,branch,card_id).card_id
            if employee_id is not None:
                employee_id=text(employee_id,"employee_id",128)
                if cards.conn.execute("SELECT 1 FROM employees WHERE branch_id=? AND employee_id=?",
                                      (branch,employee_id)).fetchone() is None:
                    raise CardAssignmentError("직원을 찾을 수 없습니다.")
            return assignments.history(branch,card_id=card_id,employee_id=employee_id,limit=limit,offset=offset)

    def employee_card_target(self, employee_id):
        """Current card and assignment, in one authorized snapshot."""
        with self._scope() as (cards,assignments,employees,session):
            employee_id=text(employee_id,"employee_id",128)
            if employees.get(session.branch_id,employee_id) is None:
                raise CardAssignmentError("직원을 찾을 수 없습니다.")
            current=assignments.current_for_employee(session.branch_id,employee_id)
            return self._assignment_target(cards,assignments,employees,session,current.card_id) if current else None

    def history_details(self, *, card_id=None, employee_id=None, start="", end="", limit=50, offset=0):
        from datetime import date, datetime, timedelta
        from app.infrastructure.system_clock import KST, today_kst
        def parse(value):
            if value == "":
                return None
            try:
                day=date.fromisoformat(value)
                if day.isoformat()!=value or day.year<1970 or day>today_kst():
                    raise ValueError
                return day
            except (TypeError,ValueError):
                raise RfidCardValidationError("period","조회 기간은 오늘까지의 YYYY-MM-DD 날짜로 지정하세요.") from None
        first,last=parse(start),parse(end)
        if first and last and first>last:
            raise RfidCardValidationError("period","시작일은 종료일보다 늦을 수 없습니다.")
        def midnight(day):
            return int(datetime.combine(day,datetime.min.time(),KST).timestamp())
        with self._scope() as (cards,assignments,_employees,session):
            branch=session.branch_id
            pagination(limit,offset)
            if card_id is None and employee_id is None:
                raise CardAssignmentError("카드 또는 직원을 지정하세요.")
            if card_id is not None:
                card_id=self._card(cards,branch,card_id).card_id
            if employee_id is not None:
                employee_id=text(employee_id,"employee_id",128)
                if cards.conn.execute("SELECT 1 FROM employees WHERE branch_id=? AND employee_id=?",
                                      (branch,employee_id)).fetchone() is None:
                    raise CardAssignmentError("직원을 찾을 수 없습니다.")
            return assignments.history_details(branch,card_id=card_id,employee_id=employee_id,
                start_at=midnight(first) if first else None,
                end_at=midnight(last+timedelta(days=1)) if last else None,limit=limit,offset=offset)

    def _register_in_scope(self,cards,session,data):
        data=registration(data)
        branch=session.branch_id
        if cards.uid_taken(branch,data.uid):
            raise DuplicateCardUID()
        if cards.live_number_taken(branch,data.card_number):
            raise DuplicateCardNumber()
        card_id=str(uuid4())
        with self._audit(cards,session).track("rfid_cards",card_id,"CREATE","RFID_CARD_CREATED"):
            return cards.insert(branch,card_id,data)

    def register(self, data):
        with self._scope(write=True) as (cards,_assignments,_employees,session):
            return self._present(self._register_in_scope(cards,session,data),session)

    def update(self, card_id, *, card_number, expected):
        """Edit sticker number, not physical UID or owning branch."""
        with self._scope(write=True) as (cards,_assignments,_employees,session):
            branch=session.branch_id
            card=self._card(cards,branch,card_id)
            self._expect(card,expected,session)
            number=text(card_number,"card_number",64)
            if card.card_number==number:
                return self._present(card,session)
            if card.status in LIVE_CARD_STATUSES and cards.live_number_taken(branch,number,exclude=card.card_id):
                raise DuplicateCardNumber()
            with self._audit(cards,session).track("rfid_cards",card.card_id,"UPDATE","RFID_CARD_UPDATED"):
                return self._present(cards.update(branch,card.card_id,card_number=number,status=card.status,expected=card),session)

    def set_status(self, card_id, status, *, expected, expected_assignment_id=_UNSPECIFIED):
        """Ordinary activation/deactivation; v8 incidents use report_incident."""
        with self._scope(write=True) as (cards,assignments,employees,session):
            branch=session.branch_id
            card=self._card(cards,branch,card_id)
            self._expect(card,expected,session)
            status=status_value(status)
            version=schema_version(cards.conn)
            current=assignments.current_for_card(branch,card.card_id)
            if expected_assignment_id is not _UNSPECIFIED and expected_assignment_id!=(current.assignment_id if current else None):
                raise RfidCardConflict()
            if card.status==status:
                return self._present(card,session)
            if version>=8 and (card.status not in LIVE_CARD_STATUSES or status in INCIDENT_STATUSES):
                raise CardStateError("분실·파손·불량 카드는 사고 처리 기능을 사용하세요. 사고 처리·폐기된 물리 카드는 복원할 수 없습니다.")
            if version<8 and status in ("DAMAGED","DEFECTIVE"):
                raise CardStateError("파손·불량 상태에는 v8 DB 업데이트가 필요합니다.")
            if card.status=="RETIRED":
                raise CardStateError("폐기된 카드는 다시 활성화할 수 없습니다.")
            if status in ("LOST","RETIRED") and current is not None:
                raise CardStateError("분실·폐기 상태 변경 전 기존 카드를 회수하세요.")
            if (status!="ENABLED" and current is not None
                    and employees.has_open_attendance(branch,current.employee_id)):
                raise CardStateError("미종료 근무 기록을 먼저 처리하세요.")
            if status in LIVE_CARD_STATUSES and cards.live_number_taken(branch,card.card_number,exclude=card.card_id):
                raise DuplicateCardNumber()
            event={"ENABLED":"RFID_CARD_ACTIVATED","DISABLED":"RFID_CARD_DEACTIVATED",
                   "LOST":"RFID_CARD_LOST","RETIRED":"RFID_CARD_RETIRED"}[status]
            with self._audit(cards,session).track("rfid_cards",card.card_id,"UPDATE",event):
                return self._present(cards.update(branch,card.card_id,card_number=card.card_number,status=status,expected=card),session)

    def _check_new_assignment(self,cards,assignments,employees,branch,card,employee_id,at,today,
                              expected_employee_revision=None):
        if card.status!="ENABLED":
            raise CardStateError("사용 가능한 카드만 할당할 수 있습니다.")
        employee=self._employee(employees,branch,employee_id,today)
        if expected_employee_revision is not None:
            if type(expected_employee_revision) is not int or expected_employee_revision<1:
                raise RfidCardValidationError("employee_revision","직원 정보 버전을 확인하세요.")
            if employee.revision!=expected_employee_revision:
                raise RfidCardConflict()
        if assignments.current_for_employee(branch,employee.employee_id) is not None:
            raise CardAssignmentError("직원에게 이미 회수되지 않은 카드가 있습니다.")
        latest=assignments.latest_return(branch,card.card_id,employee.employee_id)
        if latest is not None and at<latest:
            raise CardAssignmentError("기존 카드 할당 이력보다 시스템 시각이 이전입니다.")
        return employee

    def _insert_assignment(self,cards,assignments,session,card,employee,at,event):
        assignment_id=str(uuid4())
        with self._audit(cards,session).track("card_assignments",assignment_id,"ASSIGN",event):
            return assignments.insert(session.branch_id,assignment_id,card.card_id,
                                      employee.employee_id,at,session.admin_id)

    def _assign_in_scope(self,cards,assignments,employees,session,card_id,employee_id,
                         *,expected_card=None,expected_employee_revision=None):
        branch=session.branch_id
        card=self._card(cards,branch,card_id)
        if expected_card is not None:
            self._expect(card,expected_card,session)
        if assignments.current_for_card(branch,card.card_id) is not None:
            raise CardAssignmentError("이미 직원에게 할당된 카드입니다.")
        at,today=self._now()
        employee=self._check_new_assignment(cards,assignments,employees,branch,card,employee_id,at,today,
                                            expected_employee_revision)
        return self._insert_assignment(cards,assignments,session,card,employee,at,"RFID_CARD_ASSIGNED")

    def assign(self, card_id, employee_id, *, expected_card=None, expected_employee_revision=None):
        with self._scope(write=True) as (cards,assignments,employees,session):
            return self._assign_in_scope(cards,assignments,employees,session,card_id,employee_id,
                expected_card=expected_card,expected_employee_revision=expected_employee_revision)

    def register_and_assign(self, employee_id, data, *, expected_employee_revision):
        """New physical card plus assignment to an existing employee, atomic."""
        from app.models.rfid_card import RfidCardInput
        if not isinstance(data,RfidCardInput):
            raise RfidCardValidationError("card","신규 카드 정보를 확인하세요.")
        if type(expected_employee_revision) is not int or expected_employee_revision<1:
            raise RfidCardValidationError("employee_revision","직원 정보 버전을 확인하세요.")
        with self._scope(write=True) as (cards,assignments,employees,session):
            card=self._register_in_scope(cards,session,data)
            return self._assign_in_scope(cards,assignments,employees,session,card.card_id,employee_id,
                expected_card=self._present(card,session),expected_employee_revision=expected_employee_revision)

    def _enroll_card_in_scope(self,conn,session,employees,employee,choice):
        """Called ONLY inside EmployeeService's authorized write transaction."""
        from app.models.rfid_card import RfidCardInput
        if not (conn.in_transaction and card_schema_complete(conn) and
                profile_schema_complete(conn) and supports_attendance_schema(conn)):
            raise RfidCardUnavailable("RFID 카드 관리 DB 구조를 확인하세요.")
        cards=RfidCardRepository(conn)
        assignments=CardAssignmentRepository(conn)
        if isinstance(choice,RfidCardInput):
            card=self._present(self._register_in_scope(cards,session,choice),session)
        elif isinstance(choice,RfidCard):
            card=choice
        else:
            raise RfidCardValidationError("card","카드를 선택하세요.")
        return self._assign_in_scope(cards,assignments,employees,session,card.card_id,
            employee.employee_id,expected_card=card,expected_employee_revision=employee.revision)

    @staticmethod
    def _return_target(assignments, branch, card, expected_assignment_id):
        current=assignments.current_for_card(branch,card.card_id)
        if current is None or current.assignment_id!=text(expected_assignment_id,"assignment_id",128):
            raise RfidCardConflict()
        return current

    def _close_assignment(self,cards,assignments,employees,session,current,at,reason,event, *, emergency=False):
        branch=session.branch_id
        if not emergency and employees.has_open_attendance(branch,current.employee_id):
            raise CardAssignmentError("미종료 근무 기록을 먼저 처리하세요.")
        last_tag=assignments.last_tag(branch,current.assignment_id)
        if at<current.assigned_at or (last_tag is not None and at<last_tag):
            raise CardAssignmentError("할당 또는 태그 기록보다 시스템 시각이 이전입니다.")
        with self._audit(cards,session).track("card_assignments",current.assignment_id,"RETURN",event):
            return assignments.close(branch,current.assignment_id,at,session.admin_id,reason)

    def revoke(self, card_id, *, expected_assignment_id, reason, expected_card=None):
        with self._scope(write=True) as (cards,assignments,employees,session):
            card=self._card(cards,session.branch_id,card_id)
            if expected_card is not None:
                self._expect(card,expected_card,session)
            current=self._return_target(assignments,session.branch_id,card,expected_assignment_id)
            reason=text(reason,"reason",500)
            at,_=self._now()
            return self._close_assignment(cards,assignments,employees,session,current,at,reason,"RFID_CARD_REVOKED")

    def reassign(self, card_id, employee_id, *, expected_assignment_id, reason,
                 expected_card=None, expected_employee_revision=None):
        """Atomic return + new assignment. Never overwrite old assignment identity."""
        with self._scope(write=True) as (cards,assignments,employees,session):
            branch=session.branch_id
            card=self._card(cards,branch,card_id)
            if expected_card is not None:
                self._expect(card,expected_card,session)
            current=self._return_target(assignments,branch,card,expected_assignment_id)
            reason=text(reason,"reason",500)
            if current.employee_id==employee_id:
                raise CardAssignmentError("현재 직원과 다른 직원을 선택하세요.")
            at,today=self._now()
            employee=self._check_new_assignment(cards,assignments,employees,branch,card,employee_id,at,today,
                                                expected_employee_revision)
            self._close_assignment(cards,assignments,employees,session,current,at,reason,"RFID_CARD_REASSIGNED_RETURN")
            return self._insert_assignment(cards,assignments,session,card,employee,at,"RFID_CARD_REASSIGNED")

    @staticmethod
    def _require_v8(cards):
        if schema_version(cards.conn)<8:
            raise CardStateError("분실·파손·불량 및 대체 카드 기능에는 v8 DB 업데이트가 필요합니다.")

    def incident_target(self,card_id):
        """Read one branch-scoped card and its one-time replacement state."""
        with self._scope() as (cards,assignments,employees,session):
            target=self._assignment_target(cards,assignments,employees,session,card_id)
            incident=None
            employee=None
            possible=False
            if schema_version(cards.conn)>=8:
                incidents=CardIncidentRepository(cards.conn)
                incident=incidents.get(session.branch_id,target.card.card_id)
                if incident and incident.assignment_id:
                    old=assignments.get(session.branch_id,incident.assignment_id)
                    employee=employees.get(session.branch_id,old.employee_id) if old else None
                    _,today=self._now()
                    possible=bool(employee and incident.replacement_assignment_id is None
                        and employment_block_reason(employee,today) is None
                        and not incidents.has_intervening_assignment(incident,employee.employee_id))
            return CardIncidentTarget(target,incident,employee.employee_code if employee else None,
                employee.name if employee else None,possible)

    def _replace_incident(self,cards,assignments,employees,session,incidents,incident,expected_replacement,at,today):
        branch=session.branch_id
        if incident.assignment_id is None or incident.replacement_assignment_id is not None:
            raise CardAssignmentError("대체 카드 지급 대상이 없거나 이미 지급되었습니다.")
        if not isinstance(expected_replacement,RfidCard):
            raise RfidCardValidationError("replacement","대체 카드를 선택하세요.")
        replacement=self._card(cards,branch,expected_replacement.card_id)
        self._expect(replacement,expected_replacement,session)
        if replacement.card_id==incident.card_id or replacement.status!="ENABLED":
            raise CardStateError("다른 사용 가능 카드만 대체 카드로 지급할 수 있습니다.")
        if assignments.current_for_card(branch,replacement.card_id) is not None:
            raise CardAssignmentError("대체 카드가 이미 할당되었습니다.")
        old=assignments.get(branch,incident.assignment_id)
        if old is None or old.card_id!=incident.card_id:
            raise RfidCardConflict()
        # Only the same employee may receive a replacement during an open shift;
        # no attendance record/event is changed by the incident operation.
        employee=self._employee(employees,branch,old.employee_id,today,allow_open=True)
        if incidents.has_intervening_assignment(incident,employee.employee_id):
            raise CardAssignmentError("이미 다른 카드 지급 이력이 있습니다. 현재 직원의 카드 상태를 확인하세요.")
        latest=assignments.latest_return(branch,replacement.card_id,employee.employee_id)
        last_tag=assignments.last_tag(branch,old.assignment_id)
        if at<incident.reported_at or (latest is not None and at<latest) or (last_tag is not None and at<last_tag):
            raise CardAssignmentError("기존 카드 이력보다 시스템 시각이 이전입니다.")
        new=self._insert_assignment(cards,assignments,session,replacement,employee,at,"RFID_CARD_REPLACEMENT_ASSIGNED")
        return incidents.complete(incident,new.assignment_id)

    def report_incident(self,card_id,status,*,expected,expected_assignment_id,reason,expected_replacement=None):
        """Immediately invalidate lost/damaged/defective card, return its
        assignment (even during an open shift), optionally issue a replacement.
        Every step, including audit, is in the same transaction.
        """
        with self._scope(write=True) as (cards,assignments,employees,session):
            self._require_v8(cards)
            branch=session.branch_id
            card=self._card(cards,branch,card_id)
            self._expect(card,expected,session)
            if not isinstance(status,str) or status not in INCIDENT_STATUSES or card.status not in LIVE_CARD_STATUSES:
                raise CardStateError("사용 가능·비활성 카드만 분실·파손·불량 처리할 수 있습니다.")
            reason=text(reason,"reason",500)
            current=assignments.current_for_card(branch,card.card_id)
            if expected_assignment_id!=(current.assignment_id if current else None):
                raise RfidCardConflict()
            if expected_replacement is not None and current is None:
                raise CardAssignmentError("기존 지급 직원이 없는 카드에는 대체 카드를 지급할 수 없습니다.")
            at,today=self._now()
            if current is not None:
                self._close_assignment(cards,assignments,employees,session,current,at,reason,
                    "RFID_CARD_INCIDENT_RETURN",emergency=True)
            event={"LOST":"RFID_CARD_LOST","DAMAGED":"RFID_CARD_DAMAGED","DEFECTIVE":"RFID_CARD_DEFECTIVE"}[status]
            with self._audit(cards,session).track("rfid_cards",card.card_id,"UPDATE",event):
                cards.update(branch,card.card_id,card_number=card.card_number,status=status,expected=card)
            incidents=CardIncidentRepository(cards.conn)
            incident=incidents.insert(CardIncident(str(uuid4()),branch,card.card_id,
                current.assignment_id if current else None,status,at,session.admin_id,reason))
            if expected_replacement is not None:
                incident=self._replace_incident(cards,assignments,employees,session,incidents,incident,expected_replacement,at,today)
            return incident

    def replace_incident(self,card_id,*,expected,expected_incident_id,expected_replacement):
        """Finish a previously reported incident, including after registering
        a new physical card with the original management number."""
        with self._scope(write=True) as (cards,assignments,employees,session):
            self._require_v8(cards)
            branch=session.branch_id
            card=self._card(cards,branch,card_id)
            self._expect(card,expected,session)
            incidents=CardIncidentRepository(cards.conn)
            incident=incidents.get(branch,card.card_id)
            if incident is None or incident.incident_id!=expected_incident_id or card.status!=incident.status:
                raise RfidCardConflict()
            at,today=self._now()
            return self._replace_incident(cards,assignments,employees,session,incidents,incident,expected_replacement,at,today)
