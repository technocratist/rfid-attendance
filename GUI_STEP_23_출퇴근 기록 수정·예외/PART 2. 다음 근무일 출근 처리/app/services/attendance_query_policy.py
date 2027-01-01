"""STEP 21 read-side rules. SQL classification is shared by rows and aggregates.

Never updates the persisted state; this is not the write-side attendance policy,
a shift scheduler, a statutory work-hours calculation, or payroll confirmation.
"""
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from app.infrastructure.system_clock import KST, local_datetime
from app.models.attendance_query import (AttendanceQueryCriteria, AttendanceEventCriteria,
    AttendanceQueryValidationError, AttendanceStatus, EVENT_OUTCOMES)
from app.models.employee import WORKPLACES

RECORD_SORTS = {
    "work_date": "work_date", "employee_name": "employee_name COLLATE NOCASE",
    "employee_code": "employee_code COLLATE NOCASE", "workplace": "workplace_code",
    "check_in_at": "check_in_at", "check_out_at": "check_out_at",
    "gross_seconds": "gross_seconds", "break_seconds": "break_seconds",
    "worked_seconds": "worked_seconds", "status": "query_status",
    "confirmed_at": "confirmed_at",
}
EVENT_SORTS = {
    "tagged_at": "tagged_at", "employee_name": "employee_name COLLATE NOCASE",
    "employee_code": "employee_code COLLATE NOCASE", "device_code": "device_code COLLATE NOCASE",
    "outcome": "outcome", "clock_quality": "clock_quality",
    "input_source": "input_source", "review_history_count": "review_history_count",
}
# Existing RFID processing produces fixed reason codes. Free-text manual notes
# and legacy/unrecognized values are never emitted through this general query DTO.
REASON_CODES = frozenset({
    "INVALID_UID", "INVALID_UID_FORMAT", "MANUAL_TEST_ONLY", "DEVICE_INACTIVE",
    "INTERRUPTED_FRAME", "UID_FRAME_TIMEOUT", "INTENT_CHANGED", "UID_TOO_LONG",
    "CARD_NOT_FOUND", "CARD_DISABLED", "CARD_LOST", "CARD_DAMAGED",
    "CARD_DEFECTIVE", "CARD_RETIRED", "CARD_UNASSIGNED", "BEFORE_ASSIGNMENT",
    "EMPLOYEE_INACTIVE", "OUTSIDE_EMPLOYMENT", "RECENT_TRANSITION",
    "CLOCK_REVERSED", "CLOCK_REVERSED_DB", "MONOTONIC_REVERSED",
    "CLOCK_DRIFT", "SESSION_REQUIRES_REVIEW", "ALREADY_CHECKED_IN",
    "BEFORE_PREVIOUS_END", "NO_OPEN_SESSION",
    "PREVIOUS_CHECKOUT_MISSING", "SHIFT_DIRECTION_UNCLEAR", "ATTENDANCE_PERIOD_LOCKED",
})


def public_reason(value):
    if not value:
        return None
    # INVALID may contain both input and clock reason separated by ';'.
    parts = value.split(";")
    return value if len(parts) <= 2 and all(p in REASON_CODES for p in parts) else "OTHER_REVIEW_REASON"


def _text(value, field, *, optional=False, maximum=128):
    if optional and value is None:
        return None
    if not isinstance(value, str) or len(value) > maximum or not all(c.isprintable() for c in value):
        raise AttendanceQueryValidationError(field, "유효한 검색어를 입력하세요.")
    value = value.strip()
    if optional and not value:
        raise AttendanceQueryValidationError(field, "식별자를 입력하세요.")
    return value


def _date(value, field):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise AttendanceQueryValidationError(field, "날짜는 YYYY-MM-DD 형식입니다.")
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or not 1970 <= parsed.year <= 9998:
            raise ValueError
    except ValueError:
        raise AttendanceQueryValidationError(field, "유효한 YYYY-MM-DD 날짜를 입력하세요.") from None
    return value


def _common(query, sorts):
    start, end = _date(query.start_date, "start_date"), _date(query.end_date, "end_date")
    if start is not None and end is not None and start > end:
        raise AttendanceQueryValidationError("end_date", "종료일은 시작일보다 빠를 수 없습니다.")
    if query.workplace_code is not None and (
        not isinstance(query.workplace_code, str) or query.workplace_code not in (*WORKPLACES, "")
    ):
        raise AttendanceQueryValidationError("workplace_code", "유효한 소속 지점을 선택하세요.")
    if not isinstance(query.sort_by, str) or query.sort_by not in sorts:
        raise AttendanceQueryValidationError("sort_by", "유효한 정렬 기준을 선택하세요.")
    if type(query.descending) is not bool:
        raise AttendanceQueryValidationError("descending", "정렬 방향을 확인하세요.")
    if type(query.limit) is not int or not 1 <= query.limit <= 500:
        raise AttendanceQueryValidationError("limit", "조회 건수는 1~500입니다.")
    if type(query.offset) is not int or not 0 <= query.offset <= 2**31 - 1:
        raise AttendanceQueryValidationError("offset", "조회 시작 위치가 올바르지 않습니다.")
    return dict(employee_id=_text(query.employee_id, "employee_id", optional=True),
                keyword=_text(query.keyword,"keyword"), start_date=start,end_date=end)


def validate_records(query):
    if not isinstance(query, AttendanceQueryCriteria):
        raise AttendanceQueryValidationError("criteria", "출퇴근 조회 조건을 확인하세요.")
    common = _common(query, RECORD_SORTS)
    status = query.status
    if status is not None:
        try:
            status = AttendanceStatus(status)
        except (ValueError, TypeError):
            raise AttendanceQueryValidationError("status", "유효한 근태 상태를 선택하세요.") from None
    return replace(query, **common, status=status,
                   employee_name=_text(query.employee_name, "employee_name"),
                   employee_code=_text(query.employee_code, "employee_code"))


def _choice(value, field, allowed):
    if value is not None and (not isinstance(value,str) or value not in allowed):
        raise AttendanceQueryValidationError(field, "유효한 조회 조건을 선택하세요.")


def validate_events(query):
    if not isinstance(query, AttendanceEventCriteria):
        raise AttendanceQueryValidationError("criteria", "RFID 이벤트 조회 조건을 확인하세요.")
    common = _common(query, EVENT_SORTS)
    _choice(query.outcome, "outcome", EVENT_OUTCOMES)
    _choice(query.reason, "reason", REASON_CODES)
    _choice(query.input_source, "input_source", {"HID", "MANUAL_TEST"})
    _choice(query.clock_quality, "clock_quality", {"LOCAL", "SUSPECT", "VERIFIED"})
    if type(query.include_success) is not bool or (not query.include_success
            and query.outcome in ("CHECK_IN","CHECK_OUT")):
        raise AttendanceQueryValidationError("include_success", "정상 이벤트 포함 조건을 확인하세요.")
    if query.has_review is not None and type(query.has_review) is not bool:
        raise AttendanceQueryValidationError("has_review", "검토 이력 조건을 확인하세요.")
    return replace(query, **common, device_id=_text(query.device_id,"device_id",optional=True),
                   record_id=_text(query.record_id,"record_id",optional=True))


def validate_id(value, field):
    return _text(value, field, optional=True) if value is not None else _required_id(field)


def _required_id(field):
    raise AttendanceQueryValidationError(field, "식별자를 입력하세요.")


def tag_boundary(value, *, inclusive_end=False):
    if value is None:
        return None
    d = date.fromisoformat(value)
    if inclusive_end:
        d += timedelta(days=1)
    return int(datetime.combine(d,time.min,tzinfo=KST).timestamp())


def timestamp_text(epoch):
    if epoch is None:
        return "—"
    try:
        return local_datetime(epoch).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError, TypeError):
        return "—"


def check_out_text(epoch, start_epoch):
    if epoch is None:
        return "—"
    try:
        end, start = local_datetime(epoch), local_datetime(start_epoch)
        days = (end.date()-start.date()).days
        if days == 0:
            return end.strftime("%H:%M:%S")
        if days == 1:
            return "익일 " + end.strftime("%H:%M:%S")
        return end.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError, TypeError):
        return "—"


def duration_text(seconds):
    if seconds is None:
        return "—"
    h, remainder = divmod(seconds,3600)
    m, s = divmod(remainder,60)
    # Preserve seconds; no hidden rounding at query time.
    return f"{h}:{m:02d}:{s:02d}"


class AttendanceStatusPolicy:
    """One SQL source of truth for global filters, sort, counts and time sums.

    Both CASE expressions operate on the calculated CTE. Read-side anomalies
    never mutate original status, confirmed_at, or evidence.
    """
    REASON_SQL = """CASE
        WHEN persisted_status='VOID' THEN 'VOID'
        WHEN persisted_status='REVIEW' THEN 'STORED_REVIEW'
        WHEN invalid_time=1 THEN 'INVALID_TIME'
        WHEN check_in_clock_quality='SUSPECT' OR check_out_clock_quality='SUSPECT'
            THEN 'CLOCK_SUSPECT'
        WHEN invalid_break=1 THEN 'INVALID_BREAK'
        WHEN check_out_at IS NULL AND :as_of-check_in_at>:max_seconds THEN 'LONG_OPEN'
        WHEN check_out_at IS NULL THEN 'OPEN'
        WHEN persisted_status='COMPLETED' AND confirmed_at IS NULL
             AND gross_seconds>:max_seconds THEN 'LONG_COMPLETED'
        WHEN persisted_status='COMPLETED' THEN NULL
        ELSE 'INCONSISTENT_STATUS'
        END"""
    STATUS_SQL = """CASE
        WHEN status_reason IS NULL THEN 'COMPLETED'
        WHEN status_reason IN ('VOID','OPEN','LONG_OPEN') THEN status_reason
        ELSE 'REVIEW' END"""
