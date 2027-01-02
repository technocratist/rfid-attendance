"""STEP 22-D. All durations/deltas are seconds. None means unknown, never zero."""
from dataclasses import dataclass
from enum import StrEnum
from app.models.calendar_query import CalendarQueryCriteria, CalendarShift, CalendarEmployee


@dataclass(frozen=True)
class ScheduleComparisonCriteria(CalendarQueryCriteria):
    """The same employee, branch affiliation and month filters as the calendar."""


class ScheduleMatchType(StrEnum):
    ONE_TO_ONE = "ONE_TO_ONE"
    ONE_TO_MANY = "ONE_TO_MANY"
    MANY_TO_ONE = "MANY_TO_ONE"
    MANY_TO_MANY = "MANY_TO_MANY"
    SCHEDULE_ONLY = "SCHEDULE_ONLY"
    ATTENDANCE_ONLY = "ATTENDANCE_ONLY"
    EXCLUDED = "EXCLUDED"


class ScheduleReviewFlag(StrEnum):
    UPCOMING = "UPCOMING"
    IN_PROGRESS = "IN_PROGRESS"
    TOLERATED = "TOLERATED"
    MATCHED = "MATCHED"
    LATE_SUSPECTED = "LATE_SUSPECTED"
    EARLY_LEAVE_SUSPECTED = "EARLY_LEAVE_SUSPECTED"
    OVERTIME_SUSPECTED = "OVERTIME_SUSPECTED"
    MISSING_CHECK_IN = "MISSING_CHECK_IN"
    MISSING_CHECK_OUT = "MISSING_CHECK_OUT"
    UNSCHEDULED = "UNSCHEDULED"
    BREAK_UNCONFIRMED = "BREAK_UNCONFIRMED"
    BREAK_MISMATCH = "BREAK_MISMATCH"
    ALLOCATION_REQUIRED = "ALLOCATION_REQUIRED"
    CLOCK_UNTRUSTED = "CLOCK_UNTRUSTED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    EXCLUDED = "EXCLUDED"


@dataclass(frozen=True)
class ActualSession:
    record_id: str
    employee_id: str
    work_date: str
    check_in_at: int
    check_out_at: int | None
    status: str
    gross_seconds: int | None
    break_seconds: int | None
    clock_suspect: bool = False
    invalid: bool = False

    @property
    def net_seconds(self):
        if self.gross_seconds is not None and self.break_seconds is not None:
            return self.gross_seconds - self.break_seconds


@dataclass(frozen=True)
class ScheduleComparisonView:
    employee_id: str
    work_date: str
    match_type: ScheduleMatchType
    schedules: tuple[CalendarShift, ...]
    records: tuple[ActualSession, ...]
    flags: frozenset[ScheduleReviewFlag]
    start_delta: int | None = None
    end_delta: int | None = None
    gross_delta: int | None = None
    break_delta: int | None = None
    net_delta: int | None = None
    comparable_net_seconds: int | None = None

    @property
    def needs_review(self):
        return ScheduleReviewFlag.REVIEW_REQUIRED in self.flags


@dataclass(frozen=True)
class MonthlySubstitutionStatistics:
    employee: CalendarEmployee
    normal_days: int
    count: int
    days: int
    planned_seconds: int | None
    comparable_seconds: int
    comparable_count: int
    upcoming_count: int
    pending_count: int
    review_count: int

    @property
    def actual_seconds(self):
        return None if self.pending_count or self.upcoming_count else self.comparable_seconds

    @property
    def has_substitution(self):
        return self.count > 0


@dataclass(frozen=True)
class ComparisonMonth:
    criteria: CalendarQueryCriteria
    as_of: int
    rows: tuple[ScheduleComparisonView, ...]
    statistics: tuple[MonthlySubstitutionStatistics, ...]
