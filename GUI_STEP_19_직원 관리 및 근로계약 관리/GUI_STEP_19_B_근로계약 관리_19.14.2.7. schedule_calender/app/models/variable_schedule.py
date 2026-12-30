"""Date-specific contractual shifts, independent from attendance and STEP 22."""
from dataclasses import dataclass

VARIABLE_SHIFT_FIELDS = ("work_date", "work_start_minute", "work_end_minute",
                         "break_start_minute", "break_end_minute")


@dataclass(frozen=True)
class VariableShift:
    work_date: str
    work_start_minute: int
    work_end_minute: int
    break_start_minute: int | None = None
    break_end_minute: int | None = None

    @property
    def gross_seconds(self):
        return (self.work_end_minute-self.work_start_minute)*60

    @property
    def break_seconds(self):
        return 0 if self.break_start_minute is None else (self.break_end_minute-self.break_start_minute)*60

    @property
    def net_seconds(self):
        return self.gross_seconds-self.break_seconds
