"""GUI-only contract input conversion and safe period presentation.

The domain Service still validates all business conditions independently.
Dates in forms are inclusive; storage uses the existing exclusive end.
"""
from dataclasses import replace
from datetime import date, timedelta
import re

from app.models.employment_term import EmploymentTermInput, EmploymentTermValidationError
from app.services.employment_term_policy import MAX_SQLITE_INT, normalize_term, term_date

LAST_FINITE_DAY = date(9998, 12, 30)
MODES = ("new", "correct", "change")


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


def prepare_term(mode, *, original=None, wage, start, last_day, indefinite):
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
    data = normalize_term(data)
    if mode == "change":
        if data.hourly_wage_krw == original.hourly_wage_krw:
            raise EmploymentTermValidationError("hourly_wage_krw", "기존 시급과 다른 시급을 입력하세요.")
        if start <= original.effective_from or (end is not None and start >= end):
            raise EmploymentTermValidationError("effective_from", "시급 변경일은 기존 계약 시작일 이후이면서 계약 기간 내부여야 합니다.")
    if mode == "correct" and data == original.as_input():
        raise EmploymentTermValidationError("term", "변경된 내용이 없습니다.")
    return data
