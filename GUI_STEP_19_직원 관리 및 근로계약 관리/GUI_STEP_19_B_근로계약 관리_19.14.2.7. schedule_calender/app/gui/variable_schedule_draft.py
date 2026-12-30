"""Pure calendar and draft operations shared by Tk UI and headless tests."""
from calendar import Calendar
from datetime import date
from app.models.contract_schedule import clock_label
from app.models.employment_term import EmploymentTermValidationError
from app.models.variable_schedule import VARIABLE_SHIFT_FIELDS
from app.services.variable_schedule_policy import parse_shift

EMPTY_CLOCKS = ("","","","")


def valid_period(start,last_day,indefinite):
    try:
        first = date.fromisoformat(start)
        last = None if indefinite else date.fromisoformat(last_day)
        if not 1970 <= first.year <= 9998 or (last and (last<first or last.year>9998)):
            return None
        return first.isoformat(),last.isoformat() if last else None
    except (TypeError,ValueError):
        return None


def in_period(day,period):
    return bool(period and day>=period[0] and (period[1] is None or day<=period[1]))


def month_cells(year,month):
    weeks=Calendar(firstweekday=6).monthdayscalendar(year,month)
    return tuple(n for week in weeks for n in week)+(0,)*(42-len(weeks)*7)


def shift_clocks(shift):
    return tuple(clock_label(getattr(shift,key),annotate=False) for key in VARIABLE_SHIFT_FIELDS[1:])


class VariableDraft:
    def __init__(self, shifts=()):
        self.original = {s.work_date:shift_clocks(s) for s in shifts}
        self.days = dict(self.original)

    def set(self,day,clocks=None):
        if clocks is None:
            self.days.pop(day,None)
        else:
            self.days[day]=tuple(clocks)

    def collect(self,period,mode):
        if period is None:
            raise EmploymentTermValidationError("effective_from","유효한 계약 기간을 먼저 입력하세요.")
        rows=[]
        for day,clocks in sorted(self.days.items()):
            if not in_period(day,period):
                # Revision: only unchanged original dates outside the successor
                # may be excluded. Edits or corrections require explicit removal.
                if mode in ("change","renew") and self.original.get(day)==clocks:
                    continue
                raise EmploymentTermValidationError("variable_shifts",f"{day}: 계약 기간 밖에 지정한 일정이 있습니다. 기간을 조정하거나 해당 날짜 지정을 해제하세요.")
            try:
                rows.append(parse_shift(day,*clocks))
            except EmploymentTermValidationError as exc:
                raise EmploymentTermValidationError("variable_shifts",f"{day}: {exc}") from None
        return tuple(rows)

    def month_totals(self,year,month,period):
        prefix=f"{year:04d}-{month:02d}-"
        rows=[(d,v) for d,v in self.days.items() if d.startswith(prefix) and in_period(d,period)]
        total=0
        invalid=0
        for day,clocks in rows:
            try:
                total+=parse_shift(day,*clocks).net_seconds
            except EmploymentTermValidationError:
                invalid+=1
        return len(rows),total if not invalid else None,invalid
