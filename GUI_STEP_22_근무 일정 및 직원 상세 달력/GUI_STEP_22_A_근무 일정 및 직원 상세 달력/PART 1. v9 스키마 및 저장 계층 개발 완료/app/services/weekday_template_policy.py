"""Storage-level validation for explicit per-weekday contract schedules."""
from app.models.work_schedule import WeekdayTemplate
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS
from app.models.employment_term import EmploymentTermValidationError
from app.services.contract_schedule_policy import fixed_totals


def normalize_weekday_templates(data):
    templates = data.weekday_templates
    def fail(message):
        raise EmploymentTermValidationError("weekday_templates", message)
    if not isinstance(templates, tuple) or len(templates)>7:
        fail("요일별 시간표는 최대 7개입니다.")
    if not templates:
        return ()
    if (data.schedule_type!="FIXED" or data.conditions_confirmed!=1 or data.variable_shifts
            or any(getattr(data,k) is not None for k in SCHEDULE_DETAIL_FIELDS)
            or data.daily_scheduled_seconds is not None or data.daily_break_seconds is not None):
        fail("요일별 시간표는 확정 고정근무 계약에만 등록하며 공통 시간표와 함께 저장할 수 없습니다.")
    seen=set()
    for t in templates:
        if not isinstance(t, WeekdayTemplate) or type(t.weekday) is not int or not 0<=t.weekday<=6 or t.weekday in seen:
            fail("요일별 시간표의 요일이 중복되었거나 유효하지 않습니다.")
        seen.add(t.weekday)
        fixed_totals(1,t.work_start_minute,t.work_end_minute,t.break_start_minute,t.break_end_minute)
    ordered=tuple(sorted(templates,key=lambda t:t.weekday))
    for a,b in zip(ordered,ordered[1:]+ordered[:1]):
        if a.weekday*1440+a.work_end_minute > b.weekday*1440+b.work_start_minute+(10080 if b.weekday<=a.weekday else 0):
            fail("요일별 근무시간이 겹칩니다. 익일 근무를 확인하세요.")
    if data.weekly_contract_days!=len(ordered) or data.weekly_contract_seconds!=sum(t.net_seconds for t in ordered):
        fail("주 소정근로시간·일수가 요일별 시간표의 합계와 일치하지 않습니다.")
    return ordered
