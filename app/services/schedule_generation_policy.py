"""Pure calendar expansion of existing contract terms; no payroll inference."""
from datetime import date, datetime, time, timedelta
from app.infrastructure.system_clock import KST
from app.models.work_schedule import WorkScheduleInput, WorkScheduleValidationError
from app.services.contract_schedule_policy import fixed_totals
from app.services.employment_term_policy import normalize_term
from app.models.employment_term import EmploymentTermValidationError

MAX_RANGE_DAYS = 366
MIN_DATE = date(1970,1,1)  # individual shift must still have nonnegative epoch
MAX_DATE = date(9998,12,31)

def parse_day(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat()!=value or not MIN_DATE<=day<=MAX_DATE:
            raise ValueError
        return day
    except (TypeError,ValueError):
        raise WorkScheduleValidationError("근무일 범위를 확인하세요. (1970-01-01~9998-12-31)") from None

def date_range(start_date,end_date):
    start,end = parse_day(start_date),parse_day(end_date)
    if end<start or (end-start).days>=MAX_RANGE_DAYS:
        raise WorkScheduleValidationError("한 번에 최대 366일의 근무 일정을 처리할 수 있습니다.")
    return start,end

def day_epoch(day):
    return int(datetime.combine(day,time.min,tzinfo=KST).timestamp())

def valid_term(term):
    try:
        normalize_term(term.as_input())
    except EmploymentTermValidationError as exc:
        raise WorkScheduleValidationError("근로계약의 근무 조건을 확인하세요.") from exc

def schedule_on(term, employee, day):
    """One normal shift or None. Contract end exclusive, resignation inclusive."""
    key=day.isoformat()
    if (not term.conditions_confirmed or key<term.effective_from
            or (term.effective_to is not None and key>=term.effective_to)
            or key<employee.hired_on or
            (employee.resigned_on is not None and key>employee.resigned_on)
            or employee.deleted_at is not None):
        return None
    if term.schedule_type=="FIXED":
        shift=next((s for s in term.effective_weekday_templates if s.weekday==day.weekday()),None)
    else:
        shift=next((s for s in term.variable_shifts if s.work_date==key),None)
    if shift is None:
        return None
    totals=fixed_totals(1,shift.work_start_minute,shift.work_end_minute,
                       shift.break_start_minute,shift.break_end_minute)
    midnight=day_epoch(day)
    start=midnight+shift.work_start_minute*60
    end=midnight+shift.work_end_minute*60
    if start<0:
        raise WorkScheduleValidationError("Unix 시각 범위를 벗어난 근무일입니다.")
    return WorkScheduleInput(key,start,end,totals["daily_break_seconds"],
           totals["weekly_contract_seconds"],term_id=term.term_id,source="GENERATED",
           break_start_at=None if shift.break_start_minute is None else midnight+shift.break_start_minute*60,
           break_end_at=None if shift.break_end_minute is None else midnight+shift.break_end_minute*60)

def expand(term, employee, start_date,end_date):
    valid_term(term)
    start,end=date_range(start_date,end_date)
    result=[]
    for i in range((end-start).days+1):
        data=schedule_on(term,employee,start+timedelta(days=i))
        if data is not None:
            result.append(data)
    return tuple(result)

def intersects(a,b):
    return a.start_at<b.end_at and b.start_at<a.end_at
