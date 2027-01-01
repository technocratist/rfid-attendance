"""Immutable commands and read models. Durations in seconds, dates in KST."""
from dataclasses import dataclass, field
from app.models.work_schedule import WorkSchedule, WorkScheduleInput
from app.models.calendar_query import TimeSegment


@dataclass(frozen=True)
class SubstitutionEmployee:
    employee_id: str
    employee_code: str
    name: str
    workplace_code: str | None
    status: str


@dataclass(frozen=True)
class SubstitutionInput:
    employee_id: str
    workplace_code: str
    reason_code: str
    detail: str = field(default="", repr=False)
    start: str = ""           # both blank = entire original interval
    end: str = ""
    pause: str = ""           # both blank = no replacement break
    resume: str = ""
    work_date: str | None = None  # specify next day for a post-midnight start


@dataclass(frozen=True)
class Substitution:
    substitution_id: str
    original_schedule_id: str
    replacement_schedule_id: str
    status: str
    created_at: int
    created_by: str
    cancelled_at: int | None
    cancelled_by: str | None
    workplace_code: str | None
    reason_code: str | None
    previous_substitution_id: str | None
    original_employee_id: str
    employee_id: str
    work_date: str
    start_at: int
    end_at: int
    planned_break_seconds: int
    break_start_at: int | None
    break_end_at: int | None
    revision: int


@dataclass(frozen=True)
class SubstitutionCoverage:
    mode: str                 # NONE, PARTIAL or FULL across all active replacements
    remaining: tuple[TimeSegment, ...]
    remaining_breaks: tuple[TimeSegment, ...]
    remaining_net_seconds: int | None
    substitute_net_seconds: int


@dataclass(frozen=True)
class SubstitutionSnapshot:
    original: WorkSchedule
    history: tuple[Substitution, ...]
    coverage: SubstitutionCoverage

    @property
    def active(self):
        return tuple(item for item in self.history if item.status == "ACTIVE")


@dataclass(frozen=True)
class SubstitutionPreview:
    schedule: WorkScheduleInput
    coverage: SubstitutionCoverage
    full_interval: bool

    @property
    def net_seconds(self):
        row = self.schedule
        return row.end_at - row.start_at - row.planned_break_seconds
