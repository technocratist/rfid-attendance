"""STEP 21 PART 2 — pure display, calendar presets and paging policy.

All filtering, ordering and aggregate calculations still belong to the
authenticated query service. No database or widget instances in this module.
"""
from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date, timedelta

from app.gui.components.date_picker import MIN_DATE, MAX_DATE
from app.gui.components.table import TableColumn
from app.gui.styles import SUCCESS, NOTE_INK, NOTE, DANGER, MUTED, BLUE, BLUE_LIGHT, DANGER_LIGHT
from app.models.attendance_query import (
    AttendanceQueryCriteria, AttendanceQueryValidationError,
    AttendanceStatus, STATUS_LABELS,
)
from app.models.employee import WORKPLACES
from app.services.attendance_query_policy import duration_text, validate_records

PAGE_SIZE = 100
PERIOD_LABELS = {"day": "일별", "week": "주별", "month": "월별",
                 "custom": "직접 지정", "all": "전체 기간"}
PERIOD_CODES = {label: key for key, label in PERIOD_LABELS.items()}
WORKPLACE_FILTERS = {"전체": None, **{name: code for code, name in WORKPLACES.items()}, "미지정": ""}
STATUS_FILTERS = {"전체": None, **{label: code for code, label in STATUS_LABELS.items()}}
PRESET_MODES = ("day", "week", "month")

# Exact DB allowlisted sort keys, with a display-only reason column.
COLUMNS = (
    TableColumn("work_date", "근무일", 108, 92, stretch=False),
    TableColumn("employee_name", "이름", 110, 78, stretch=False),
    TableColumn("employee_code", "사번", 78, 60, stretch=False),
    TableColumn("status", "근태 상태", 120, 92, stretch=False),
    TableColumn("check_in_at", "출근", 96, 82, stretch=False),
    TableColumn("check_out_at", "퇴근", 155, 95, stretch=False),
    TableColumn("gross_seconds", "체류시간", 100, 80, anchor="e", stretch=False),
    TableColumn("break_seconds", "휴게시간", 100, 80, anchor="e", stretch=False),
    TableColumn("worked_seconds", "순근무시간", 106, 86, anchor="e", stretch=False),
    TableColumn("workplace", "소속 지점", 190, 100, stretch=False),
    TableColumn("confirmed_at", "근태 확정", 95, 75, stretch=False),
    TableColumn("reason", "검토 사유 · 시각 비교", 190, 100, stretch=False),
)
SORTABLE = frozenset(c.key for c in COLUMNS if c.key != "reason")
COLORS = {
    AttendanceStatus.COMPLETED: (SUCCESS, "#EDF9F1"),
    AttendanceStatus.OPEN: (BLUE, BLUE_LIGHT),
    AttendanceStatus.LONG_OPEN: (NOTE_INK, NOTE),
    AttendanceStatus.REVIEW: (DANGER, DANGER_LIGHT),
    AttendanceStatus.VOID: (MUTED, "#EDF1F6"),
}
REASONS = {
    "OPEN": "퇴근 미기록",
    "LONG_OPEN": "미종료 기준시간 초과",
    "LONG_COMPLETED": "장시간 근무 검토",
    "STORED_REVIEW": "기존 검토 대상",
    "INVALID_TIME": "비정상 출퇴근 시각",
    "INVALID_BREAK": "비정상 휴게 기록",
    "CLOCK_SUSPECT": "시스템 시각 이상",
    "INCONSISTENT_STATUS": "기록 상태 불일치",
    "VOID": "무효 처리",
}


@dataclass(frozen=True)
class Period:
    mode: str
    anchor: date
    start: date
    end: date

    @property
    def start_text(self):
        return self.start.isoformat()

    @property
    def end_text(self):
        return self.end.isoformat()


def period_bounds(mode, anchor, today):
    """Incoming anchor may be any day inside the period. Clamp to today/min.

    Week starts Monday. The current week/month ends today, never in the future.
    Date arithmetic is pure; caller injects the existing KST clock.
    """
    latest = min(today, MAX_DATE)
    if latest < MIN_DATE or mode not in PRESET_MODES:
        raise ValueError("Invalid attendance period")
    anchor = min(max(anchor, MIN_DATE), latest)
    if mode == "day":
        start = end = anchor
    elif mode == "week":
        start = anchor - timedelta(days=anchor.weekday())
        end = start + timedelta(days=6)
    else:
        start = anchor.replace(day=1)
        end = anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
    return Period(mode, anchor, max(start, MIN_DATE), min(end, latest))


def shift_period(period, direction, today):
    """Return neighbour period, or None at earliest/current boundary."""
    if direction not in (-1, 1):
        raise ValueError("Invalid period direction")
    mode, anchor = period.mode, period.anchor
    if mode == "day":
        candidate = anchor + timedelta(days=direction)
        if not MIN_DATE <= candidate <= min(today, MAX_DATE):
            return None
    elif mode == "week":
        first = anchor - timedelta(days=anchor.weekday())
        candidate = first + timedelta(days=direction * 7)
        if candidate + timedelta(days=6) < MIN_DATE or candidate > min(today, MAX_DATE):
            return None
    elif mode == "month":
        index = anchor.year * 12 + anchor.month - 1 + direction
        year, month0 = divmod(index, 12)
        if not MIN_DATE.year <= year <= MAX_DATE.year:
            return None
        candidate = date(year, month0 + 1, 1)
        if candidate > min(today, MAX_DATE):
            return None
    else:
        raise ValueError("Invalid period mode")
    return period_bounds(mode, candidate, today)


def choose_anchor(value, today):
    """Valid custom start date, or today when switching from all/blank."""
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value and MIN_DATE <= day <= min(today, MAX_DATE):
            return day
    except (ValueError, TypeError):
        pass
    return min(today, MAX_DATE)


def criteria_from_fields(*, name, code, workplace, status, start, end,
                         sort_by="work_date", descending=True, limit=PAGE_SIZE,
                         today, employee_id=None):
    if workplace not in WORKPLACE_FILTERS:
        raise AttendanceQueryValidationError("workplace_code", "유효한 소속 지점을 선택하세요.")
    if status not in STATUS_FILTERS:
        raise AttendanceQueryValidationError("status", "유효한 근태 상태를 선택하세요.")
    result = validate_records(AttendanceQueryCriteria(
        employee_id=employee_id, employee_name=name, employee_code=code, workplace_code=WORKPLACE_FILTERS[workplace],
        status=STATUS_FILTERS[status], start_date=start or None, end_date=end or None,
        sort_by=sort_by, descending=descending, limit=limit,
    ))
    for field in ("start_date", "end_date"):
        value = getattr(result, field)
        if value is not None and date.fromisoformat(value) > min(today, MAX_DATE):
            raise AttendanceQueryValidationError(field, "미래 날짜는 조회 기간으로 선택할 수 없습니다.")
    return result


def sorted_criteria(criteria, key):
    if key not in SORTABLE:
        raise ValueError("Invalid table sort")
    descending = not criteria.descending if key == criteria.sort_by else False
    return replace(criteria, sort_by=key, descending=descending, offset=0)


def page_criteria(criteria, total, direction):
    if direction not in (-1, 1):
        raise ValueError("Invalid page direction")
    target = criteria.offset + direction * criteria.limit
    if target < 0 or target >= total:
        return None
    return replace(criteria, offset=target)


def fetch_page(loader, criteria):
    """Rebase a page once if records disappear between page requests.

    Each service result includes the entire filtered aggregate from the same
    read snapshot as its rows. Never calculate statistics from visible rows.
    """
    page = loader(criteria)
    if criteria.offset and criteria.offset >= page.total:
        offset = ((page.total - 1) // criteria.limit) * criteria.limit if page.total else 0
        criteria = replace(criteria, offset=offset)
        page = loader(criteria)
    return criteria, page


def page_text(page):
    if page.total == 0:
        return "조회 결과 0건"
    if not page.items:
        return f"전체 {page.total:,}건 · 결과가 변경되었습니다. 다시 조회하세요."
    return f"전체 {page.total:,}건 · {page.offset+1:,}~{page.offset+len(page.items):,}건 표시"


def row_values(row):
    """No UID / phone / private review text. Row is the Part 1 immutable DTO."""
    name = row.employee_name + (" (삭제)" if row.employee_deleted else
                                " (퇴직)" if row.employee_status == "RESIGNED" else "")
    return (row.work_date, name, row.employee_code, row.status_label,
            row.check_in_text, row.check_out_text, row.gross_text, row.break_text,
            row.worked_text, row.workplace_name or "미지정",
            "확정" if row.confirmed else "미확정", REASONS.get(row.status_reason, getattr(row,"timing_label","") or "—"))


def summary_values(stats):
    return {
        "employees": f"{stats.employee_count:,}명",
        "days": f"{stats.work_day_count:,}일",
        "completed": f"{stats.completed_count:,}건",
        "worked": duration_text(stats.worked_seconds),
        "totals": f"체류 {duration_text(stats.gross_seconds)}  ·  휴게 {duration_text(stats.break_seconds)}",
        "statuses": (f"미퇴근 {stats.open_count:,}  ·  장시간 {stats.long_open_count:,}  ·  "
                     f"검토 {stats.review_count:,}  ·  무효 {stats.void_count:,}"),
        "confirmed": f"확정 완료 {stats.confirmed_completed_count:,}건 · 순근무 {duration_text(stats.confirmed_worked_seconds)}",
    }


def scope_caption(employee):
    name = "".join(c if c.isprintable() else " " for c in employee.employee_name)
    code = "".join(c if c.isprintable() else " " for c in employee.employee_code)
    state = " (삭제)" if employee.deleted else " (퇴직)" if employee.status == "RESIGNED" else ""
    return f"{name} ({code}){state}"


def lifetime_text(stats):
    return (f"전체 이력 {stats.record_count:,}건 · 정상 완료 {stats.completed_count:,}건 / "
            f"{stats.work_day_count:,}일 · 누적 순근무 {duration_text(stats.worked_seconds)}")
