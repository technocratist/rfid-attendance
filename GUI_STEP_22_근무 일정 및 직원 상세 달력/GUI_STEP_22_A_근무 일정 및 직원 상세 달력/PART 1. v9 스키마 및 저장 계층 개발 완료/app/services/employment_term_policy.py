"""Pure input and timeline policy. No wage-law or payroll calculations here."""
from dataclasses import replace
from datetime import date, timedelta

from app.models.employment_term import (
    EmploymentTermInput, EmploymentTermValidationError, SCHEDULE_TYPES,
)
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS
from app.services.contract_schedule_policy import validate_schedule_details
from app.services.variable_schedule_policy import normalize_shifts
from app.services.weekday_template_policy import normalize_weekday_templates
from app.models.employee import EmployeeValidationError
from app.services.employee_policy import text, iso_date

# Same horizon as the employee/calendar UI; avoids SQLite's overlap trigger's
# sentinel ('9999-12-31') colliding with an actual contract start.
END_OF_TIME = "9999-12-31"
MAX_SQLITE_INT = (1 << 63) - 1


def identifier(value, field):
    try:
        return text(value, field, 128)
    except EmployeeValidationError:
        raise EmploymentTermValidationError(field, "유효한 식별자를 입력하세요.") from None


def term_date(value, field, *, optional=False):
    try:
        result = iso_date(value, field, optional=optional)
        if result is not None and not 1970 <= date.fromisoformat(result).year <= 9998:
            raise ValueError
        return result
    except (EmployeeValidationError, ValueError):
        raise EmploymentTermValidationError(field, "1970~9998년의 실제 날짜를 YYYY-MM-DD 형식으로 입력하세요.") from None


def _integer(value, field, low, high, *, optional=False):
    if value is None and optional:
        return None
    if type(value) is not int or not low <= value <= high:
        raise EmploymentTermValidationError(field, f"{low}~{high} 범위의 정수를 입력하세요.")
    return value


def normalize_term(data):
    if not isinstance(data, EmploymentTermInput):
        raise EmploymentTermValidationError("term", "근로계약 정보를 입력하세요.")
    start = term_date(data.effective_from, "effective_from")
    end = term_date(data.effective_to, "effective_to", optional=True)
    if end is not None and end <= start:
        raise EmploymentTermValidationError("effective_to", "적용 종료일(미포함)은 시작일보다 늦어야 합니다.")
    wage = _integer(data.hourly_wage_krw, "hourly_wage_krw", 1, MAX_SQLITE_INT)
    if not isinstance(data.schedule_type, str) or data.schedule_type not in SCHEDULE_TYPES:
        raise EmploymentTermValidationError("schedule_type", "고정근무 또는 변동근무를 선택하세요.")
    seconds = _integer(data.weekly_contract_seconds, "weekly_contract_seconds", 0, 144000, optional=True)
    days = _integer(data.weekly_contract_days, "weekly_contract_days", 1, 7, optional=True)
    normal = _integer(data.normal_worker_days_per_week, "normal_worker_days_per_week", 1, 7, optional=True)
    first = _integer(data.week_start_weekday, "week_start_weekday", 0, 6)
    rest = _integer(data.weekly_rest_weekday, "weekly_rest_weekday", 0, 6, optional=True)
    if data.schedule_type == "FIXED":
        if seconds is None:
            raise EmploymentTermValidationError("weekly_contract_seconds", "고정근무의 주 소정근로시간을 입력하세요.")
        if days is None:
            raise EmploymentTermValidationError("weekly_contract_days", "고정근무의 주 소정근로일수를 입력하세요.")
    confirmed = _integer(data.conditions_confirmed, "conditions_confirmed", 0, 1)
    gross = _integer(data.daily_scheduled_seconds, "daily_scheduled_seconds", 1, 86400, optional=True)
    breaks = _integer(data.daily_break_seconds, "daily_break_seconds", 0, 86399, optional=True)
    if confirmed and ((seconds is None) != (days is None) or (seconds is not None and seconds <= 0)):
        raise EmploymentTermValidationError("weekly_contract_seconds", "주 소정근로시간과 일수를 함께 입력하고 시간은 0보다 커야 합니다.")
    if (gross is None) != (breaks is None):
        raise EmploymentTermValidationError("daily_break_seconds", "일별 근무시간과 휴게시간을 함께 입력하세요.")
    if gross is not None:
        if not confirmed or breaks >= gross:
            raise EmploymentTermValidationError("daily_break_seconds", "휴게시간은 일별 근무시간보다 짧아야 합니다.")
        if days is None or seconds != (gross - breaks) * days:
            raise EmploymentTermValidationError("weekly_contract_seconds", "주 소정근로시간은 일별 순근무시간 × 주 소정근로일수와 일치해야 합니다.")
    validate_schedule_details(data)
    templates = normalize_weekday_templates(data)
    shifts = normalize_shifts(data.variable_shifts, start=start, end=end, schedule_type=data.schedule_type, confirmed=confirmed)
    try:
        note = text(data.note, "note", 500, optional=True)
    except EmployeeValidationError:
        raise EmploymentTermValidationError("note", "메모는 500자 이내의 일반 텍스트로 입력하세요.") from None
    return replace(data, effective_from=start, effective_to=end, hourly_wage_krw=wage,
                   weekly_contract_seconds=seconds, weekly_contract_days=days,
                   normal_worker_days_per_week=normal, week_start_weekday=first,
                   daily_scheduled_seconds=gross, daily_break_seconds=breaks, conditions_confirmed=confirmed,
                   weekly_rest_weekday=rest, note=note, variable_shifts=shifts, weekday_templates=templates)


def validate_employee_period(employee, data):
    if data.effective_from < employee.hired_on:
        raise EmploymentTermValidationError("effective_from", "계약 시작일은 입사일보다 이전일 수 없습니다.")
    if employee.resigned_on is not None:
        if data.effective_from > employee.resigned_on:
            raise EmploymentTermValidationError("effective_from", "퇴직일 이후의 계약은 등록할 수 없습니다.")
        if data.effective_to is None or date.fromisoformat(data.effective_to) - timedelta(days=1) > date.fromisoformat(employee.resigned_on):
            raise EmploymentTermValidationError("effective_to", "퇴직일(포함)을 넘는 계약 기간은 등록할 수 없습니다.")


def period_difference(start, end, other_start, other_end):
    """Parts of [start,end) not covered by the other interval."""
    last, other_last = end or END_OF_TIME, other_end or END_OF_TIME
    if other_start >= last or other_last <= start:
        return [(start, end)]
    windows = []
    if start < other_start:
        windows.append((start, other_start))
    if other_last < last:
        windows.append((other_last, end))
    return windows


def affected_windows(before, after):
    """Periods whose contract coverage or calculation fields may change.

    A note-only edit does not affect calculations. A boundary-only edit
    does not alter the intersection of the old and new contract.
    """
    fields = ("hourly_wage_krw", "schedule_type", "weekly_contract_seconds",
              "weekly_contract_days", "normal_worker_days_per_week",
              "week_start_weekday", "weekly_rest_weekday", "daily_scheduled_seconds",
              "daily_break_seconds", "conditions_confirmed") + SCHEDULE_DETAIL_FIELDS
    if (before.weekday_templates != after.weekday_templates
            or any(getattr(before, name) != getattr(after, name) for name in fields)):
        return [(before.effective_from, before.effective_to),
                (after.effective_from, after.effective_to)]
    old = {s.work_date:s for s in before.variable_shifts}
    new = {s.work_date:s for s in after.variable_shifts}
    changed_days = [(d, (date.fromisoformat(d)+timedelta(days=1)).isoformat())
                    for d in sorted(old.keys() | new.keys()) if old.get(d)!=new.get(d)]
    return (changed_days + period_difference(before.effective_from, before.effective_to,
                              after.effective_from, after.effective_to)
            + period_difference(after.effective_from, after.effective_to,
                                before.effective_from, before.effective_to))
