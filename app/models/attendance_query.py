"""STEP 21.1/2 — immutable, read-only administrative attendance projections."""
from dataclasses import dataclass, field
from enum import StrEnum


class AttendanceStatus(StrEnum):
    COMPLETED = "COMPLETED"
    OPEN = "OPEN"
    LONG_OPEN = "LONG_OPEN"
    REVIEW = "REVIEW"
    VOID = "VOID"


STATUS_LABELS = {
    AttendanceStatus.COMPLETED: "출퇴근 완료",
    AttendanceStatus.OPEN: "미퇴근",
    AttendanceStatus.LONG_OPEN: "장시간 미퇴근",
    AttendanceStatus.REVIEW: "검토 필요",
    AttendanceStatus.VOID: "무효",
}

EVENT_OUTCOMES = frozenset({"CHECK_IN", "CHECK_OUT", "DUPLICATE", "UNREGISTERED",
                            "INACTIVE", "REVIEW", "INVALID"})


@dataclass(frozen=True)
class AttendanceQueryCriteria:
    employee_id: str | None = None
    keyword: str = ""                # name OR code
    employee_name: str = ""          # separate AND filters
    employee_code: str = ""
    workplace_code: str | None = None  # None = all; "" = unassigned
    start_date: str | None = None     # inclusive local work_date
    end_date: str | None = None
    status: AttendanceStatus | str | None = None
    sort_by: str = "work_date"
    descending: bool = True
    limit: int = 100
    offset: int = 0


@dataclass(frozen=True)
class AttendanceEventCriteria:
    employee_id: str | None = None
    keyword: str = ""
    workplace_code: str | None = None
    start_date: str | None = None     # inclusive KST tag dates
    end_date: str | None = None
    outcome: str | None = None
    reason: str | None = None         # fixed RFID reason token, not free-text
    device_id: str | None = None
    input_source: str | None = None
    clock_quality: str | None = None
    has_review: bool | None = None    # explicit review history exists
    include_success: bool = False    # exception list by default
    sort_by: str = "tagged_at"
    descending: bool = True
    limit: int = 100
    offset: int = 0
    record_id: str | None = None     # exact direct evidence or explicit review link


@dataclass(frozen=True)
class AttendanceRecordView:
    record_id: str
    branch_id: str
    branch_code: str
    employee_id: str
    employee_code: str
    employee_name: str = field(repr=False)
    workplace_code: str | None
    workplace_name: str | None        # current HR workplace, not historical snapshot
    employee_status: str
    employee_deleted: bool
    work_date: str
    check_in_at: int
    check_out_at: int | None
    check_in_text: str
    check_out_text: str
    gross_seconds: int | None
    break_seconds: int                # sum actually stored, not schedule inference
    break_count: int
    untimed_breaks: int
    worked_seconds: int | None        # arithmetic, NOT payable hours
    gross_text: str
    break_text: str
    worked_text: str
    persisted_status: str
    status: AttendanceStatus
    status_label: str
    status_reason: str | None         # derived fixed code
    stored_review_reason: str | None  # known code only; free-text redacted
    confirmed_at: int | None
    confirmed_by: str | None
    confirmed: bool
    check_in_event_id: str | None
    check_out_event_id: str | None
    check_in_clock_quality: str | None
    check_out_clock_quality: str | None
    review_history_count: int
    revision: int
    timing_label: str = ""


@dataclass(frozen=True)
class AttendanceStatistics:
    record_count: int
    employee_count: int
    work_day_count: int               # distinct employee + date of valid completed records
    completed_count: int
    open_count: int
    long_open_count: int
    review_count: int
    void_count: int
    gross_seconds: int
    break_seconds: int
    worked_seconds: int
    confirmed_completed_count: int
    confirmed_worked_seconds: int

    @property
    def review_required_count(self):
        return self.long_open_count + self.review_count


@dataclass(frozen=True)
class EmployeeAttendanceStatistics:
    employee_id: str
    employee_code: str
    employee_name: str = field(repr=False)
    workplace_code: str | None
    statistics: AttendanceStatistics


@dataclass(frozen=True)
class AttendanceEmployeeScope:
    employee_id: str
    employee_code: str
    employee_name: str = field(repr=False)
    workplace_code: str | None
    status: str
    deleted: bool


@dataclass(frozen=True)
class AttendanceRecordPage:
    items: tuple[AttendanceRecordView, ...]
    statistics: AttendanceStatistics  # whole filter, before LIMIT/OFFSET
    limit: int
    offset: int
    as_of: int                        # one classification clock for rows and summary
    employee: AttendanceEmployeeScope | None = None
    lifetime_statistics: AttendanceStatistics | None = None  # exact employee, unfiltered

    @property
    def total(self):
        return self.statistics.record_count


@dataclass(frozen=True)
class AttendanceEventView:
    event_id: str
    branch_id: str
    branch_code: str
    device_id: str
    device_code: str
    device_name: str
    assignment_id: str | None
    employee_id: str | None
    employee_code: str | None
    employee_name: str | None = field(repr=False)
    workplace_code: str | None
    employee_deleted: bool
    uid_masked: str = field(repr=False)
    tagged_at: int
    tagged_text: str
    created_at: int
    outcome: str
    reason: str | None
    input_source: str
    clock_quality: str
    record_id: str | None            # direct check-in/out evidence ONLY
    review_history_count: int


@dataclass(frozen=True)
class AttendanceEventReviewView:
    review_id: str
    record_id: str | None
    resolution: str
    created_at: int
    created_text: str
    # Deliberately omit free-text review reason and administrator credentials.


@dataclass(frozen=True)
class AttendanceEventDetail:
    event: AttendanceEventView
    linked_record_ids: tuple[str, ...]  # explicit attendance_event_reviews + direct evidence
    uid_revealed: bool = False
    raw_uid: str | None = field(default=None, repr=False)
    normalized_uid: str | None = field(default=None, repr=False)
    related_records: tuple[AttendanceRecordView, ...] = ()
    review_history: tuple[AttendanceEventReviewView, ...] = ()


@dataclass(frozen=True)
class AttendanceEventPage:
    items: tuple[AttendanceEventView, ...]
    total: int
    limit: int
    offset: int


class AttendanceQueryError(Exception):
    """Safe business errors; no query text, UIDs, or employee details."""
    

class AttendanceQueryValidationError(AttendanceQueryError):
    def __init__(self, field, message):
        self.field = field
        super().__init__(message)


class AttendanceQueryNotFound(AttendanceQueryError):
    def __init__(self):
        super().__init__("해당 지점에서 조회할 기록을 찾을 수 없습니다.")


class AttendanceQueryUnavailable(AttendanceQueryError):
    pass


class AttendanceQueryPermissionDenied(AttendanceQueryError):
    def __init__(self):
        super().__init__("카드 UID 원문은 최고 관리자만 조회할 수 있습니다.")
