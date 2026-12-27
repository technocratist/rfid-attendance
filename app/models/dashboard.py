"""Read-only dashboard snapshot. No Tk or SQLite dependencies."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.infrastructure.system_clock import KST, local_datetime


@dataclass(frozen=True)
class DayBounds:
    date: str
    start: int
    end: int


def kst_day_bounds(epoch: int) -> DayBounds:
    """Half-open KST calendar day, independent of the host OS timezone."""
    today = local_datetime(epoch).date()
    start = datetime(today.year, today.month, today.day, tzinfo=KST)
    return DayBounds(today.isoformat(), int(start.timestamp()),
                     int((start + timedelta(days=1)).timestamp()))


@dataclass(frozen=True)
class DashboardSummary:
    branch_code: str
    branch_name: str
    as_of: int
    total_employees: int
    active_employees: int
    check_in_today: int
    check_out_today: int
    working_now: int
    review_records: int
    abnormal_open_records: int
    unreviewed_events: int

    @property
    def review_needed(self) -> int:
        # These are review items of different types, not unique people.
        return self.review_records + self.abnormal_open_records + self.unreviewed_events

    @property
    def date(self) -> str:
        return kst_day_bounds(self.as_of).date

    @property
    def updated_label(self) -> str:
        return local_datetime(self.as_of).strftime("%Y-%m-%d %H:%M:%S KST")
