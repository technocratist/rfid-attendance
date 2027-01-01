"""Employment term inputs and immutable read snapshots (no GUI dependencies)."""
from dataclasses import dataclass

from app.models.employee import Employee
from app.models.variable_schedule import VariableShift
from app.models.work_schedule import WeekdayTemplate

SCHEDULE_TYPES = frozenset({"FIXED", "VARIABLE"})


@dataclass(frozen=True)
class EmploymentTermInput:
    """Dates are ISO date strings; effective_to is EXCLUSIVE, None is open-ended."""
    effective_from: str
    effective_to: str | None
    hourly_wage_krw: int
    schedule_type: str
    weekly_contract_seconds: int | None = None
    weekly_contract_days: int | None = None
    normal_worker_days_per_week: int | None = None
    week_start_weekday: int = 0
    weekly_rest_weekday: int | None = None
    note: str | None = None
    daily_scheduled_seconds: int | None = None
    daily_break_seconds: int | None = None
    conditions_confirmed: int = 0
    # Mon=bit 0, Sun=bit 6. End/break minutes may extend into next day.
    # All NULL means no clock/weekday details were recorded (legacy contracts).
    work_weekday_mask: int | None = None
    work_start_minute: int | None = None
    work_end_minute: int | None = None
    break_start_minute: int | None = None
    break_end_minute: int | None = None
    variable_shifts: tuple[VariableShift, ...] = ()
    weekday_templates: tuple[WeekdayTemplate, ...] = ()


@dataclass(frozen=True)
class EmploymentTerm:
    term_id: str
    employee_id: str
    effective_from: str
    effective_to: str | None
    hourly_wage_krw: int
    schedule_type: str
    weekly_contract_seconds: int | None
    weekly_contract_days: int | None
    normal_worker_days_per_week: int | None
    week_start_weekday: int
    weekly_rest_weekday: int | None
    note: str | None
    created_at: int
    daily_scheduled_seconds: int | None = None
    daily_break_seconds: int | None = None
    conditions_confirmed: int = 0
    # Mon=bit 0, Sun=bit 6. End/break minutes may extend into next day.
    # All NULL means no clock/weekday details were recorded (legacy contracts).
    work_weekday_mask: int | None = None
    work_start_minute: int | None = None
    work_end_minute: int | None = None
    break_start_minute: int | None = None
    break_end_minute: int | None = None
    variable_shifts: tuple[VariableShift, ...] = ()
    weekday_templates: tuple[WeekdayTemplate, ...] = ()

    @property
    def daily_net_seconds(self):
        return (self.daily_scheduled_seconds - self.daily_break_seconds
                if self.daily_scheduled_seconds is not None and self.daily_break_seconds is not None else None)

    @property
    def has_schedule_details(self):
        return self.work_weekday_mask is not None

    @property
    def effective_weekday_templates(self):
        """Explicit v9 pattern, or a lossless view of the v6 uniform fields."""
        if self.weekday_templates:
            return self.weekday_templates
        if self.has_schedule_details and self.recurring_pattern_enabled:
            return tuple(WeekdayTemplate(i,self.work_start_minute,self.work_end_minute,
                       self.break_start_minute,self.break_end_minute)
                       for i in range(7) if self.work_weekday_mask & (1<<i))
        return ()

    @property
    def recurring_pattern_enabled(self):
        # Legacy flag means a fixed contract, not that concrete weekdays exist.
        # STEP 22 must also check has_schedule_details before generating dates.
        return self.conditions_confirmed == 1 and self.schedule_type == "FIXED"

    @property
    def weekly_conditions_ready(self):
        return self.conditions_confirmed == 1 and self.weekly_contract_seconds is not None and self.weekly_contract_days is not None

    def as_input(self):
        return EmploymentTermInput(**{name: getattr(self, name)
                                     for name in EmploymentTermInput.__dataclass_fields__})


@dataclass(frozen=True)
class EmploymentTermPage:
    items: tuple[EmploymentTerm, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class EmploymentTermOverview:
    """One consistent authenticated read for the employee's contract screen."""
    employee: Employee
    as_of: str
    history: EmploymentTermPage
    current: EmploymentTerm | None
    current_review_required: bool = False
    supports_conditions: bool = False
    supports_schedule_details: bool = False
    supports_variable_schedule: bool = False
    supports_weekday_templates: bool = False


class EmploymentTermError(Exception):
    """Safe domain errors, no raw SQL or submitted personal data."""


class EmploymentTermValidationError(EmploymentTermError):
    def __init__(self, field, message):
        self.field = field
        super().__init__(message)


class EmploymentTermNotFound(EmploymentTermError):
    def __init__(self):
        super().__init__("근로계약 또는 직원을 찾을 수 없습니다.")


class EmploymentTermOverlap(EmploymentTermError):
    def __init__(self):
        super().__init__("기존 근로계약과 적용 기간이 겹칩니다.")


class EmploymentTermConflict(EmploymentTermError):
    def __init__(self):
        super().__init__("근로계약이 변경되었습니다. 다시 조회한 후 처리하세요.")


class EmploymentTermStateError(EmploymentTermError):
    pass


class EmploymentTermUnavailable(EmploymentTermError):
    pass
