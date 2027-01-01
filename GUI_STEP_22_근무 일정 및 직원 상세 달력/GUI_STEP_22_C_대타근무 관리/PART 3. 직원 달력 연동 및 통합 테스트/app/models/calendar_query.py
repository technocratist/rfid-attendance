"""Immutable, display-independent scheduled-work views. No payroll decisions."""
from dataclasses import dataclass
from enum import Enum
from app.models.work_schedule import WorkScheduleError


class CalendarDayStatus(str, Enum):
    OUTSIDE_EMPLOYMENT = "OUTSIDE_EMPLOYMENT"
    OUTSIDE_CONTRACT = "OUTSIDE_CONTRACT"
    DESIGNATED_OFF = "DESIGNATED_OFF"
    WORK = "WORK"
    CANCELLED = "CANCELLED"
    MISSING = "MISSING"
    REGULAR_OFF = "REGULAR_OFF"
    UNSPECIFIED = "UNSPECIFIED"
    SUBSTITUTED = "SUBSTITUTED"
    REVIEW = "REVIEW"


class CalendarQueryValidationError(WorkScheduleError):
    pass


class CalendarQueryUnavailable(WorkScheduleError):
    pass


@dataclass(frozen=True)
class CalendarQueryCriteria:
    year: int
    month: int
    workplace_code: str | None = None  # current HR workplace, not authentication branch
    employee_id: str | None = None
    keyword: str = ""                  # name/code/position; not phone
    position: str | None = None
    firstweekday: int = 6              # Python calendar: Sunday=6


@dataclass(frozen=True)
class CalendarEmployee:
    employee_id: str
    employee_code: str
    name: str
    position: str | None
    workplace_code: str | None
    hired_on: str
    resigned_on: str | None
    status: str


@dataclass(frozen=True)
class CalendarContract:
    term_id: str
    effective_from: str
    effective_to: str | None           # exclusive
    schedule_type: str
    conditions_confirmed: bool


@dataclass(frozen=True)
class TimeSegment:
    start_at: int
    end_at: int

    @property
    def seconds(self):
        return self.end_at - self.start_at


@dataclass(frozen=True)
class CalendarTransfer:
    substitution_id: str
    start_at: int
    end_at: int
    original_name: str
    original_code: str
    replacement_name: str
    replacement_code: str
    workplace_code: str | None


@dataclass(frozen=True)
class CalendarShift:
    schedule_id: str
    employee_id: str
    work_date: str
    start_at: int
    end_at: int
    planned_break_seconds: int
    break_start_at: int | None
    break_end_at: int | None
    contracted_seconds: int
    term_id: str | None
    source: str
    status: str
    kind: str                          # NORMAL / EXTRA / SUBSTITUTE
    revision: int
    substitution_ids: tuple[str, ...]
    segments: tuple[TimeSegment, ...]  # effective planned coverage; cancelled/fully replaced = empty
    breaks: tuple[TimeSegment, ...]    # known break intervals inside coverage
    effective_break_seconds: int | None # None if partially substituted duration-only break

    transfers: tuple[CalendarTransfer, ...] = ()

    @property
    def gross_seconds(self):
        return sum(s.seconds for s in self.segments)

    @property
    def net_seconds(self):
        return None if self.effective_break_seconds is None else self.gross_seconds - self.effective_break_seconds


@dataclass(frozen=True)
class ExpectedShift:
    start_at: int
    end_at: int
    break_start_at: int | None
    break_end_at: int | None
    planned_break_seconds: int


@dataclass(frozen=True)
class EmployeeCalendarDay:
    work_date: str
    status: CalendarDayStatus
    contract_id: str | None
    day_type: str | None                # explicit work_day_status.day_type only
    expected: ExpectedShift | None
    shifts: tuple[CalendarShift, ...]   # includes cancelled rows and replaced originals
    missing_normal: bool
    review_reasons: tuple[str, ...]

    @property
    def has_work(self):
        return any(s.segments for s in self.shifts)


@dataclass(frozen=True)
class CalendarStatistics:
    employee_count: int = 0             # employees with an effective shift
    work_day_count: int = 0              # distinct employee-days with effective shift
    calendar_work_day_count: int = 0     # distinct dates with effective shift
    shift_count: int = 0
    normal_shift_count: int = 0
    extra_shift_count: int = 0
    substitute_shift_count: int = 0
    normal_employee_count: int = 0
    extra_employee_count: int = 0
    substitute_employee_count: int = 0
    gross_seconds: int = 0
    break_seconds: int | None = 0
    net_seconds: int | None = 0
    missing_count: int = 0
    cancelled_shift_count: int = 0
    review_day_count: int = 0
    unspecified_day_count: int = 0
    unknown_break_shift_count: int = 0
    normal_net_seconds: int | None = 0
    extra_net_seconds: int | None = 0
    substitute_net_seconds: int | None = 0


@dataclass(frozen=True)
class EmployeeCalendarView:
    employee: CalendarEmployee
    contracts: tuple[CalendarContract, ...]
    days: tuple[EmployeeCalendarDay, ...]
    statistics: CalendarStatistics


@dataclass(frozen=True)
class DailyEmployeeView:
    employee: CalendarEmployee
    day: EmployeeCalendarDay


@dataclass(frozen=True)
class TimelineBand:
    start_at: int
    end_at: int
    scheduled_count: int               # unique employees on a shift, incl breaks
    on_duty_min_count: int              # known active outside break
    on_duty_max_count: int              # includes duration-only, unknown break placement
    substitute_count: int              # unique employees with substitute coverage


@dataclass(frozen=True)
class TimelineShift:
    employee: CalendarEmployee
    shift: CalendarShift
    segments: tuple[TimeSegment, ...]   # clipped to selected civil date (may be carry-in)
    breaks: tuple[TimeSegment, ...]


@dataclass(frozen=True)
class DailyScheduleView:
    work_date: str
    employees: tuple[DailyEmployeeView, ...]
    statistics: CalendarStatistics      # work_date attribution only, including overnight remainder
    timeline_shifts: tuple[TimelineShift, ...]
    timeline: tuple[TimelineBand, ...]  # civil date, including prior-day spill-in

    @property
    def planned_employees(self):
        return tuple(v for v in self.employees if v.day.has_work)


@dataclass(frozen=True)
class BranchCalendarView:
    year: int
    month: int
    firstweekday: int
    cells: tuple[int, ...]
    employees: tuple[EmployeeCalendarView, ...]
    days: tuple[DailyScheduleView, ...]
    statistics: CalendarStatistics
