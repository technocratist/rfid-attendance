"""GUI-only contract input conversion and safe period presentation.

The domain Service still validates all business conditions independently.
Dates in forms are inclusive; storage uses the existing exclusive end.
"""
from dataclasses import dataclass, replace
from datetime import date, timedelta
import re

from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS, clock_label
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.models.employment_term import EmploymentTermInput, EmploymentTermValidationError
from app.services.employment_term_policy import MAX_SQLITE_INT, normalize_term, term_date

LAST_FINITE_DAY = date(9998, 12, 30)
MODES = ("new", "correct", "change", "renew")


def parse_wage(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,19}", value.strip()):
        raise EmploymentTermValidationError("hourly_wage_krw", "계약 시급은 숫자로만 입력하세요.")
    amount = int(value.strip())
    if not 1 <= amount <= MAX_SQLITE_INT:
        raise EmploymentTermValidationError("hourly_wage_krw", "계약 시급은 0보다 큰 정수여야 합니다.")
    return amount


def exclusive_end(inclusive, indefinite):
    if type(indefinite) is not bool:
        raise EmploymentTermValidationError("effective_to", "계약 기간 유형을 선택하세요.")
    if indefinite:
        return None
    end = date.fromisoformat(term_date(inclusive, "effective_to"))
    if end > LAST_FINITE_DAY:
        raise EmploymentTermValidationError("effective_to", "계약 마지막 날짜는 9998-12-30까지 선택하세요.")
    return (end + timedelta(days=1)).isoformat()


def inclusive_end(exclusive):
    if exclusive is None:
        return ""
    raw = term_date(exclusive, "effective_to")
    last = date.fromisoformat(raw) - timedelta(days=1)
    return term_date(last.isoformat(), "effective_to")


def end_label(exclusive):
    if exclusive is None:
        return "종료일 없음"
    try:
        return inclusive_end(exclusive)
    except (EmploymentTermValidationError, ValueError, OverflowError):
        return "확인 필요"


# Shared input form, but the operation remains explicit: never infer a
# correction/change/renewal from the entered dates or wages.
REVISION_OPTIONS = {
    "change": "기존 계약 기간 내 조건 변경",
    "renew": "새 계약 기간으로 갱신",
}


@dataclass(frozen=True)
class PeriodDraft:
    start: str
    last_day: str
    indefinite: bool


def initial_period_draft(mode, *, original=None, default_start=""):
    if mode not in MODES or (mode == "new") != (original is None):
        raise EmploymentTermValidationError("term", "계약 편집 상태를 확인하세요.")
    if mode == "new":
        return PeriodDraft(default_start, "", False)
    if mode == "renew":
        # Exclusive old end is the first day after its last inclusive day.
        # Open-ended contracts require an explicit new start.
        return PeriodDraft(original.effective_to or "", "", original.effective_to is None)
    try:
        last_day = inclusive_end(original.effective_to)
    except (EmploymentTermValidationError, ValueError, OverflowError):
        last_day = ""
    return PeriodDraft("" if mode == "change" else original.effective_from,
                       last_day, original.effective_to is None)


def start_label(start):
    try:
        return term_date(start, "effective_from")
    except EmploymentTermValidationError:
        return "확인 필요"


def wage_label(amount):
    return f"{amount:,}원" if type(amount) is int and 1 <= amount <= MAX_SQLITE_INT else "확인 필요"


def period_status(term, employee, as_of, *, review_required=False):
    """Calendar classification only; not an attendance or wage entitlement."""
    try:
        data = normalize_term(term.as_input())
        if data.effective_from < employee.hired_on:
            return "review"
        if data.effective_to is not None and as_of >= data.effective_to:
            return "expired"
        if employee.resigned_on is not None and as_of > employee.resigned_on:
            return "resigned"
        if employee.resigned_on is not None and data.effective_from > employee.resigned_on:
            return "review"
        if as_of < data.effective_from:
            return "future"
        return "review" if review_required else "current"
    except EmploymentTermValidationError:
        return "review"


STATUS_LABELS = {
    "current": "현재 적용", "expired": "만료", "future": "시작 예정",
    "resigned": "퇴직 후 종료", "review": "검토 필요",
}


def prepare_term(mode, *, original=None, wage, start, last_day, indefinite, conditions=None, variable_shifts=None):
    """Construct a domain DTO while preserving all existing work conditions."""
    if mode not in MODES or (mode == "new") != (original is None):
        raise EmploymentTermValidationError("term", "계약 편집 상태를 확인하세요.")
    amount = parse_wage(wage)
    start = term_date(start, "effective_from")
    end = original.effective_to if mode == "change" else exclusive_end(last_day, indefinite)
    if mode == "new":
        # Existing schema requires FIXED or VARIABLE; only VARIABLE permits
        # unknown weekly conditions. Explicitly provisional until 19.12/13.
        data = EmploymentTermInput(start, end, amount, "VARIABLE")
    else:
        data = replace(original.as_input(), effective_from=start,
                       effective_to=end, hourly_wage_krw=amount)
    if conditions is not None:
        if conditions.get("schedule_type") == PRESERVE_UNCONFIRMED:
            if original is None or original.conditions_confirmed != 0 or variable_shifts:
                raise EmploymentTermValidationError("schedule_type", "미확정 상태 유지는 기존 미확정 계약에만 적용됩니다.")
            # No re-parsing or upgrading unknown historical conditions.
        else:
            data = replace(data, **parse_conditions(conditions))
    if data.schedule_type == "FIXED":
        data = replace(data, variable_shifts=())
    elif variable_shifts is not None:
        data = replace(data, variable_shifts=variable_shifts)
    data = normalize_term(data)
    if mode == "change":
        comparable = replace(original.as_input(), variable_shifts=tuple(
            s for s in original.variable_shifts if s.work_date >= start))
        if replace(data, effective_from=original.effective_from) == comparable:
            raise EmploymentTermValidationError("hourly_wage_krw", "시급 또는 근무조건을 변경하세요.")
        if start <= original.effective_from or (end is not None and start >= end):
            raise EmploymentTermValidationError("effective_from", "조건 변경일은 기존 계약 시작일 이후이면서 계약 기간 내부여야 합니다.")
    if mode == "correct" and data == original.as_input():
        raise EmploymentTermValidationError("term", "변경된 내용이 없습니다.")
    return data


SCHEDULE_LABELS = {"FIXED": "고정근무", "VARIABLE": "변동근무"}
WEEKDAYS = ("월", "화", "수", "목", "금", "토", "일")

PRESERVE_UNCONFIRMED = "기존 근로조건 유지 (미확정)"


def schedule_options(original):
    choices = tuple(SCHEDULE_LABELS.values())
    return (*choices, PRESERVE_UNCONFIRMED) if original is not None and original.conditions_confirmed == 0 else choices


def initial_condition_values(original, *, details=False):
    """Load saved values exactly; do not manufacture legacy days or clock times."""
    def old(key, default=""):
        value = getattr(original, key, None)
        return default if value is None else str(value)

    schedule = "" if original is None else (SCHEDULE_LABELS[original.schedule_type]
                  if original.conditions_confirmed else PRESERVE_UNCONFIRMED)
    values = {
        "schedule_type": schedule,
        "weekly_contract_seconds": duration_label(original.weekly_contract_seconds) if original else "",
        "weekly_contract_days": old("weekly_contract_days"),
        "normal_worker_days_per_week": old("normal_worker_days_per_week"),
        "week_start_weekday": WEEKDAYS[original.week_start_weekday] if original else WEEKDAYS[0],
        "weekly_rest_weekday": WEEKDAYS[original.weekly_rest_weekday] if original and original.weekly_rest_weekday is not None else "",
        "daily_scheduled_seconds": duration_label(original.daily_scheduled_seconds) if original else "",
        "daily_break_seconds": duration_label(original.daily_break_seconds) if original else "00:00",
    }
    if details:
        for key in SCHEDULE_DETAIL_FIELDS[1:]:
            values[key] = clock_label(getattr(original, key, None), annotate=False)
    return values


def existing_weekly_summary(original):
    return bool(original and (original.weekly_contract_seconds is not None
                              or original.weekly_contract_days is not None))


def unconfirmed_hint(original):
    if original is None:
        return "근무 유형을 선택하세요."
    weekly = duration_label(original.weekly_contract_seconds) or "미지정"
    days = f"{original.weekly_contract_days}일" if original.weekly_contract_days is not None else "미지정"
    return (f"기존 미확정 근로조건 유지: {SCHEDULE_LABELS[original.schedule_type]} · "
            f"주 {weekly} / {days}. 근로조건을 확정하려면 근무 유형을 직접 선택하세요.")



def duration_label(seconds):
    if type(seconds) is not int or seconds < 0:
        return ""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}" + (f":{secs:02d}" if secs else "")


def parse_duration(value, field, *, optional=False):
    value = value.strip()
    if not value and optional:
        return None
    if not re.fullmatch(r"[0-9]{1,2}:[0-5][0-9](?::[0-5][0-9])?", value):
        raise EmploymentTermValidationError(field, "시간을 HH:MM 형식으로 입력하세요. 예: 08:30")
    parts = list(map(int, value.split(":")))
    return parts[0] * 3600 + parts[1] * 60 + (parts[2] if len(parts) == 3 else 0)


def parse_days(value, field):
    if value == "":
        return None
    if value not in tuple(str(n) for n in range(1, 8)):
        raise EmploymentTermValidationError(field, "1~7일 중 선택하세요.")
    return int(value)


def parse_conditions(values):
    schedule = next((k for k, v in SCHEDULE_LABELS.items() if v == values["schedule_type"]), None)
    if schedule is None:
        raise EmploymentTermValidationError("schedule_type", "고정근무 또는 변동근무를 선택하세요.")
    if values.get("weekday_templates"):
        templates = values["weekday_templates"]
        if schedule != "FIXED":
            raise EmploymentTermValidationError("weekday_templates", "고정근무만 요일별 시간표를 등록할 수 있습니다.")
        if values["week_start_weekday"] not in WEEKDAYS or values["weekly_rest_weekday"] not in ("", *WEEKDAYS):
            raise EmploymentTermValidationError("week_start_weekday", "기준 요일을 확인하세요.")
        return dict(schedule_type=schedule, conditions_confirmed=1,
                    weekday_templates=templates, weekly_contract_days=len(templates),
                    weekly_contract_seconds=sum(t.net_seconds for t in templates),
                    normal_worker_days_per_week=parse_days(values["normal_worker_days_per_week"], "normal_worker_days_per_week"),
                    week_start_weekday=WEEKDAYS.index(values["week_start_weekday"]),
                    weekly_rest_weekday=WEEKDAYS.index(values["weekly_rest_weekday"]) if values["weekly_rest_weekday"] else None,
                    daily_scheduled_seconds=None, daily_break_seconds=None,
                    **dict.fromkeys(SCHEDULE_DETAIL_FIELDS))
    if values.get("schedule_details"):
        if schedule != "FIXED":
            raise EmploymentTermValidationError("schedule_type", "근무 요일·시각은 고정근무에만 적용됩니다.")
        result = parse_fixed_schedule(values["work_weekday_mask"], values["work_start_minute"],
                                      values["work_end_minute"], values["break_start_minute"],
                                      values["break_end_minute"])
        if values["week_start_weekday"] not in WEEKDAYS or values["weekly_rest_weekday"] not in ("", *WEEKDAYS):
            raise EmploymentTermValidationError("week_start_weekday", "기준 요일을 확인하세요.")
        return dict(schedule_type=schedule, conditions_confirmed=1, weekday_templates=(),
                    normal_worker_days_per_week=parse_days(values["normal_worker_days_per_week"], "normal_worker_days_per_week"),
                    week_start_weekday=WEEKDAYS.index(values["week_start_weekday"]),
                    weekly_rest_weekday=WEEKDAYS.index(values["weekly_rest_weekday"]) if values["weekly_rest_weekday"] else None,
                    **result)
    days = parse_days(values["weekly_contract_days"], "weekly_contract_days")
    normal = parse_days(values["normal_worker_days_per_week"], "normal_worker_days_per_week")
    gross = breaks = None
    if values["uniform"]:
        gross = parse_duration(values["daily_scheduled_seconds"], "daily_scheduled_seconds")
        breaks = parse_duration(values["daily_break_seconds"], "daily_break_seconds")
        if days is None:
            raise EmploymentTermValidationError("weekly_contract_days", "주 소정근로일수를 선택하세요.")
        seconds = (gross - breaks) * days
    else:
        seconds = parse_duration(values["weekly_contract_seconds"], "weekly_contract_seconds", optional=True)
    if values["week_start_weekday"] not in WEEKDAYS or values["weekly_rest_weekday"] not in ("", *WEEKDAYS):
        raise EmploymentTermValidationError("week_start_weekday", "기준 요일을 확인하세요.")
    return dict(schedule_type=schedule, weekday_templates=(), weekly_contract_days=days,
                weekly_contract_seconds=seconds, normal_worker_days_per_week=normal,
                week_start_weekday=WEEKDAYS.index(values["week_start_weekday"]),
                weekly_rest_weekday=WEEKDAYS.index(values["weekly_rest_weekday"]) if values["weekly_rest_weekday"] else None,
                daily_scheduled_seconds=gross, daily_break_seconds=breaks, conditions_confirmed=1,
                **dict.fromkeys(SCHEDULE_DETAIL_FIELDS))


def condition_label(term):
    if term.conditions_confirmed != 1:
        return "미확정"
    return SCHEDULE_LABELS.get(term.schedule_type, "검토 필요")


def weekly_label(term):
    if not term.weekly_conditions_ready:
        return "미확정"
    mask = term.work_weekday_mask
    if term.weekday_templates:
        days = f"{len(term.weekday_templates)}일 / " + "·".join(WEEKDAYS[t.weekday] for t in term.weekday_templates)
    elif mask is None:
        days = f"{term.weekly_contract_days}일"
    elif type(mask) is int and 1 <= mask <= 127:
        names = [name for i, name in enumerate(WEEKDAYS) if mask & (1 << i)]
        days = f"{len(names)}일 / {'·'.join(names)}"
    else:
        days = "요일 미등록"
    return f"{duration_label(term.weekly_contract_seconds)} / {days}"


def daily_label(term):
    if term.conditions_confirmed != 1:
        return "미확정"
    if term.weekday_templates:
        return " / ".join(f"{WEEKDAYS[t.weekday]} {duration_label(t.net_seconds)}" for t in term.weekday_templates)
    if term.variable_shifts:
        return f"일정 {len(term.variable_shifts)}일 등록"
    if term.daily_net_seconds is None:
        return "별도 일정"
    return f"{duration_label(term.daily_net_seconds)} (휴게 {duration_label(term.daily_break_seconds)})"

def weekday_ranges(term):
    """Complete, compact projections; no guessed time for older contracts."""
    work = " / ".join(f"{WEEKDAYS[t.weekday]} {clock_label(t.work_start_minute)}~{clock_label(t.work_end_minute)}"
                      for t in term.weekday_templates)
    rest = " / ".join(f"{WEEKDAYS[t.weekday]} " + (f"{clock_label(t.break_start_minute)}~{clock_label(t.break_end_minute)}"
                      if t.break_start_minute is not None else "없음") for t in term.weekday_templates)
    return work, rest
