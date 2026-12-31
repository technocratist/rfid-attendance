"""Immutable read model for the STEP 19.15 employee roster."""
from dataclasses import dataclass

from app.models.employee import Employee
from app.models.rfid_card import EmployeeCardSummary
from app.models.employment_term import EmploymentTerm


@dataclass(frozen=True)
class EmployeeRosterItem:
    employee: Employee
    current: EmploymentTerm | None
    review_required: bool = False
    card: EmployeeCardSummary | None = None


@dataclass(frozen=True)
class EmployeeRosterPage:
    as_of: str
    items: tuple[EmployeeRosterItem, ...]
    total: int
    limit: int
    offset: int
