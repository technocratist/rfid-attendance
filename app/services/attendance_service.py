"""STEP 07: atomic attendance processing. Caller owns connection lifetime."""
from datetime import datetime, timezone, timedelta
from app.infrastructure.duplicate_guard import DuplicateGuard
from app.repositories.settings_repository import SettingsRepository
from app.services.attendance_policy import session_review_reason
from app.models.attendance_result import AttendanceResult
from app.models.rfid_input import RFIDInput
from app.repositories.card_repository import CardRepository
from app.repositories.employee_repository import EmployeeRepository
from app.repositories.assignment_repository import AssignmentRepository
from app.repositories.attendance_event_repository import AttendanceEventRepository
from app.repositories.attendance_record_repository import AttendanceRecordRepository

class AttendanceService:
    def __init__(self, conn, branch_id: str, device_id: str):
        self.conn, self.branch_id, self.device_id = conn, branch_id, device_id
        self.cards = CardRepository(conn)
        self.employees = EmployeeRepository(conn)
        self.assignments = AssignmentRepository(conn)
        self.events = AttendanceEventRepository(conn)
        self.records = AttendanceRecordRepository(conn)
        self.settings = SettingsRepository(conn)
        self.guard = DuplicateGuard()
        self._pending_guard = None

    def process(self, scan: RFIDInput) -> AttendanceResult:
        # Acquire write lock before reading current session to avoid concurrent toggles.
        if self.conn.in_transaction:
            raise RuntimeError('Service requires its own transaction')
        self._pending_guard = None
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            result = self._process(scan)
            self.conn.commit()
            if self._pending_guard is not None:
                self.guard.remember(*self._pending_guard)
            return result
        except BaseException:
            self.conn.rollback()
            raise

    def _process(self, scan):
        b, d = self.branch_id, self.device_id
        device = self.conn.execute('''SELECT d.is_active, b.timezone FROM devices d
            JOIN branches b ON b.branch_id=d.branch_id WHERE d.branch_id=? AND d.device_id=?''', (b,d)).fetchone()
        if device is None:
            raise ValueError('Unknown device or branch')
        if device['timezone'] != 'Asia/Seoul':
            raise ValueError('STEP 07 supports Asia/Seoul only')
        assignment = employee = None
        def finish(outcome, reason=None, record_id=None):
            eid = self.events.insert(b,d,scan,outcome,reason,assignment['assignment_id'] if assignment else None)
            return AttendanceResult(eid,outcome,scan.tagged_at,reason,
                employee['employee_id'] if employee else None,
                employee['name'] if employee else None,record_id)
        if scan.input_source not in ('HID','MANUAL_TEST'):
            raise ValueError('Invalid input source')
        if not scan.is_valid:
            return finish('INVALID',scan.reason or 'INVALID_UID')
        if scan.input_source == 'MANUAL_TEST':
            return finish('REVIEW','MANUAL_TEST_ONLY')
        if not device['is_active']:
            return finish('INACTIVE','DEVICE_INACTIVE')
        card = self.cards.get_card_by_uid(b,scan.normalized_uid)
        if card is None:
            return finish('UNREGISTERED','CARD_NOT_FOUND')
        if card['status'] != 'ENABLED':
            return finish('INACTIVE','CARD_'+card['status'])
        assignment = self.assignments.get_active_assignment(b,card['card_id'])
        if assignment is None:
            return finish('INACTIVE','CARD_UNASSIGNED')
        if scan.tagged_at < assignment['assigned_at']:
            return finish('REVIEW','BEFORE_ASSIGNMENT')
        employee = self.employees.get_employee(b,assignment['employee_id'])
        if employee is None or employee['status'] != 'ACTIVE':
            return finish('INACTIVE','EMPLOYEE_INACTIVE')
        e = employee['employee_id']
        # Modern Korean local dates, no external tzdata needed on Windows.
        work_date = datetime.fromtimestamp(scan.tagged_at,timezone(timedelta(hours=9))).date().isoformat()
        if work_date < employee['hired_on'] or (employee['resigned_on'] and work_date > employee['resigned_on']):
            return finish('INACTIVE','OUTSIDE_EMPLOYMENT')
        window = self.settings.positive_int('duplicate_window_seconds')
        maximum = self.settings.positive_int('review_session_max_seconds')
        last = self.events.latest_debounce(b,e)
        key = (b,e)
        duplicate = self.guard.is_duplicate(key, scan.received_monotonic, window)
        if last is not None and scan.tagged_at < last:
            return finish('REVIEW','CLOCK_REVERSED')
        if duplicate or (last is not None and scan.tagged_at-last < window):
            self._pending_guard = (key, scan.received_monotonic)
            return finish('DUPLICATE','RECENT_TRANSITION')
        self._pending_guard = (key, scan.received_monotonic)
        session = self.records.get_unclosed(b,e)
        if session:
            rid = session['record_id']
            elapsed = scan.tagged_at-session['check_in_at']
            reason = session_review_reason(session['status'], elapsed, maximum)
            if reason:
                return finish('REVIEW',reason,rid)
            result = finish('CHECK_OUT',record_id=rid)
            self.records.close(b,rid,scan.tagged_at,result.event_id)
            return result
        end = self.records.latest_end(b,e)
        if end is not None and scan.tagged_at < end:
            return finish('REVIEW','BEFORE_PREVIOUS_END')
        result = finish('CHECK_IN')
        rid = self.records.open(b,e,work_date,scan.tagged_at,result.event_id)
        return AttendanceResult(result.event_id,result.outcome,result.tagged_at,None,e,employee['name'],rid)
