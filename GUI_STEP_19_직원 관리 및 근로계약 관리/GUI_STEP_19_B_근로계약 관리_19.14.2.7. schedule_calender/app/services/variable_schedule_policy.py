"""Validation for dated shift plans; does not infer legally contracted weekly hours."""
from datetime import date
from app.models.employment_term import EmploymentTermValidationError
from app.models.variable_schedule import VariableShift, VARIABLE_SHIFT_FIELDS
from app.services.contract_schedule_policy import parse_fixed_schedule, fixed_totals

MAX_SHIFTS = 3660  # bound editor size and audited snapshot; ~10 years of daily shifts


def _error(message):
    raise EmploymentTermValidationError("variable_shifts", message)


def parse_shift(day, start, end, break_start="", break_end=""):
    from app.services.employment_term_policy import term_date
    day = term_date(day, "variable_shifts")
    times = parse_fixed_schedule(1, start, end, break_start, break_end)
    return VariableShift(day, *(times[k] for k in VARIABLE_SHIFT_FIELDS[1:]))


def normalize_shifts(shifts, *, start, end, schedule_type, confirmed):
    from app.services.employment_term_policy import term_date
    if not isinstance(shifts, tuple) or len(shifts) > MAX_SHIFTS:
        _error("날짜별 일정은 최대 3,660일까지 등록할 수 있습니다.")
    if shifts and (schedule_type != "VARIABLE" or confirmed != 1):
        _error("날짜별 근무 일정은 확정된 변동근무 계약에만 등록할 수 있습니다.")
    checked = []
    seen = set()
    for shift in shifts:
        if not isinstance(shift, VariableShift):
            _error("날짜별 일정 형식이 올바르지 않습니다.")
        day = term_date(shift.work_date, "variable_shifts")
        if day < start or (end is not None and day >= end):
            _error(f"{day}: 계약 기간 내의 근무일만 지정할 수 있습니다.")
        if day in seen:
            _error(f"{day}: 같은 날짜의 근무 일정이 중복되었습니다.")
        seen.add(day)
        try:
            fixed_totals(1, shift.work_start_minute, shift.work_end_minute,
                         shift.break_start_minute, shift.break_end_minute)
        except EmploymentTermValidationError as exc:
            _error(f"{day}: {exc}")
        checked.append(shift)
    checked.sort(key=lambda s:s.work_date)
    previous_end = None
    for shift in checked:
        offset = date.fromisoformat(shift.work_date).toordinal()*1440
        if previous_end is not None and offset+shift.work_start_minute < previous_end:
            _error(f"{shift.work_date}: 전날 익일 근무와 시간이 겹칩니다.")
        previous_end = offset+shift.work_end_minute
    return tuple(checked)
