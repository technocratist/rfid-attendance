"""Committed attendance outcome, independent of CLI/GUI."""
from dataclasses import dataclass

@dataclass(frozen=True)
class AttendanceResult:
    event_id: str
    outcome: str
    tagged_at: int
    reason: str | None = None
    employee_id: str | None = None
    employee_name: str | None = None
    record_id: str | None = None
    clock_quality: str = "LOCAL"
