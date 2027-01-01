"""Immutable caller-owned schedule inputs and snapshots (STEP 22-A PART 1)."""
from dataclasses import dataclass, field

WEEKDAY_TEMPLATE_FIELDS = ("weekday", "work_start_minute", "work_end_minute",
                           "break_start_minute", "break_end_minute")


@dataclass(frozen=True)
class WeekdayTemplate:
    weekday: int                     # Monday=0, Sunday=6
    work_start_minute: int
    work_end_minute: int             # may exceed 1440 (next day)
    break_start_minute: int | None = None
    break_end_minute: int | None = None

    @property
    def net_seconds(self):
        return (self.work_end_minute-self.work_start_minute-
                (0 if self.break_start_minute is None else self.break_end_minute-self.break_start_minute))*60


@dataclass(frozen=True)
class WorkScheduleInput:
    work_date: str                   # KST shift starting date
    start_at: int                    # UTC Unix seconds
    end_at: int
    planned_break_seconds: int = 0
    contracted_seconds: int = 0
    schedule_kind: str = "CONTRACTED"
    note: str | None = field(default=None, repr=False)
    term_id: str | None = None
    source: str = "MANUAL"
    break_start_at: int | None = None
    break_end_at: int | None = None


@dataclass(frozen=True)
class WorkSchedule:
    schedule_id: str
    employee_id: str
    work_date: str
    start_at: int
    end_at: int
    planned_break_seconds: int
    contracted_seconds: int
    schedule_kind: str
    status: str
    note: str | None = field(repr=False)
    created_at: int
    updated_at: int
    term_id: str | None
    source: str
    break_start_at: int | None
    break_end_at: int | None
    revision: int

    @property
    def planned_net_seconds(self):
        return self.end_at-self.start_at-self.planned_break_seconds

    def as_input(self):
        return WorkScheduleInput(**{f:getattr(self,f) for f in WorkScheduleInput.__dataclass_fields__})


@dataclass(frozen=True)
class WorkSchedulePage:
    items: tuple[WorkSchedule, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class ScheduleSubstitution:
    substitution_id: str
    original_schedule_id: str
    replacement_schedule_id: str
    status: str
    reason: str = field(repr=False)
    created_at: int
    created_by: str
    cancelled_at: int | None
    cancelled_by: str | None


class WorkScheduleError(Exception):
    pass


class WorkScheduleConflict(WorkScheduleError):
    pass


class WorkScheduleNotFound(WorkScheduleError):
    pass


class WorkScheduleValidationError(WorkScheduleError):
    pass


class WorkScheduleUnavailable(WorkScheduleError):
    pass
