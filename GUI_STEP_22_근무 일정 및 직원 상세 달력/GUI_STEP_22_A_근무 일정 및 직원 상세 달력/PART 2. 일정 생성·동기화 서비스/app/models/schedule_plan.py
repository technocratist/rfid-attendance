"""Immutable, reviewable schedule reconciliation plans (STEP 22-A PART 2)."""
from dataclasses import dataclass, field
from app.models.work_schedule import WorkSchedule, WorkScheduleInput

@dataclass(frozen=True)
class ScheduleChange:
    action: str  # ADD / CHANGE / CANCEL / KEEP / PROTECTED / BLOCKED
    work_date: str
    before: WorkSchedule | None = None
    after: WorkScheduleInput | None = None
    reasons: tuple[str, ...] = ()

@dataclass(frozen=True)
class SchedulePlan:
    employee_id: str
    start_date: str | None
    end_date: str | None
    as_of_date: str
    changes: tuple[ScheduleChange, ...]
    # Bind to source contract/employee versions and exact DB rows. Never
    # trust a plan supplied by the GUI as an authority for writes.
    source_snapshot: tuple = field(repr=False)

    @property
    def counts(self):
        return {action: sum(c.action == action for c in self.changes)
                for action in ("ADD","CHANGE","CANCEL","KEEP","PROTECTED","BLOCKED")}

    @property
    def can_apply(self):
        return not any(c.action == "BLOCKED" for c in self.changes)

@dataclass(frozen=True)
class ScheduleApplyResult:
    plan: SchedulePlan
    created_ids: tuple[str, ...]
    cancelled_ids: tuple[str, ...]

@dataclass(frozen=True)
class ContractSchedulePreview:
    operation: str
    employee_id: str
    next_term_id: str
    before: object | None = field(repr=False)
    data: object = field(repr=False)
    plan: SchedulePlan
