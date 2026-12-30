"""Pure validation for new or edited employee information."""
from datetime import date
import re
import unicodedata

from app.models.employee import EMPLOYEE_STATUSES, EMPLOYEE_POSITIONS, WORKPLACES, EmployeeInput, EmployeeValidationError


def text(value, field, max_length, *, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str) or any(unicodedata.category(ch).startswith("C") for ch in value):
        raise EmployeeValidationError(field, "올바른 텍스트를 입력하세요.")
    value = value.strip()
    if not value and optional:
        return None
    if not 1 <= len(value) <= max_length:
        raise EmployeeValidationError(field, f"1~{max_length}자로 입력하세요.")
    return value


def iso_date(value, field, *, optional=False):
    value = text(value, field, 10, optional=optional)
    if value is None:
        return None
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
    except ValueError:
        raise EmployeeValidationError(field, "날짜는 YYYY-MM-DD 형식의 실제 날짜를 입력하세요.") from None
    return value


def normalize_phone(value):
    value = text(value, "phone", 40, optional=True)
    if value is None:
        return None
    # Requested Korean/Japanese business policy: exact 11 digits and one
    # of the configured prefixes, either contiguous or canonical hyphens.
    flat = re.fullmatch(r"(010|070|080|090)([0-9]{4})([0-9]{4})", value)
    dashed = re.fullmatch(r"(010|070|080|090)-([0-9]{4})-([0-9]{4})", value)
    match = flat or dashed
    if match is None:
        raise EmployeeValidationError("phone", "전화번호는 010·070·080·090으로 시작하는 11자리 숫자 또는 3-4-4 형식으로 입력하세요.")
    return "-".join(match.groups())


def normalize_employee(data, *, legacy_position=None):
    if not isinstance(data, EmployeeInput):
        raise EmployeeValidationError("employee", "직원 정보 입력값이 필요합니다.")
    code = text(data.employee_code, "employee_code", 64)
    name = text(data.name, "name", 100)
    position = text(data.position, "position", 80, optional=True)
    if position is not None and position not in EMPLOYEE_POSITIONS and position != legacy_position:
        raise EmployeeValidationError("position", "직책은 아르바이트, 계약직, 정규직 중 선택하세요.")
    workplace = text(data.workplace_code, "workplace_code", 20, optional=True)
    if workplace is not None and workplace not in WORKPLACES:
        raise EmployeeValidationError("workplace_code", "지정된 소속 지점을 선택하세요.")
    phone = normalize_phone(data.phone)
    hired = iso_date(data.hired_on, "hired_on")
    resigned = iso_date(data.resigned_on, "resigned_on", optional=True)
    status = data.status
    if not isinstance(status, str) or status not in EMPLOYEE_STATUSES:
        raise EmployeeValidationError("status", "유효한 재직 상태를 선택하세요.")
    if resigned is not None and resigned < hired:
        raise EmployeeValidationError("resigned_on", "퇴직일은 입사일보다 이전일 수 없습니다.")
    if status == "RESIGNED" and resigned is None:
        raise EmployeeValidationError("resigned_on", "퇴직 상태에는 퇴직일이 필요합니다.")
    # Retain the existing attendance policy: a planned resignation date may
    # coexist with ACTIVE/INACTIVE; tags after that date are already denied.
    return EmployeeInput(code, name, hired, phone, position, status, resigned, workplace)


def validate_search(keyword, status, limit, offset, *, search_target="all",
                    workplace=None, position=None, sort_by=None, descending=False):
    keyword = text(keyword, "keyword", 100, optional=True) or ""
    if status is not None and (not isinstance(status, str) or status not in EMPLOYEE_STATUSES):
        raise EmployeeValidationError("status", "유효한 재직 상태를 선택하세요.")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise EmployeeValidationError("limit", "조회 수는 1~500이어야 합니다.")
    if type(offset) is not int or not 0 <= offset <= 2**31-1:
        raise EmployeeValidationError("offset", "조회 시작 위치가 올바르지 않습니다.")
    if search_target not in ("all", "name", "code", "phone"):
        raise EmployeeValidationError("search_target", "검색 대상을 선택하세요.")
    if workplace is not None and (not isinstance(workplace, str) or workplace not in ("", *WORKPLACES)):
        raise EmployeeValidationError("workplace", "소속 지점을 선택하세요.")
    if position is not None and (not isinstance(position, str) or position not in ("", "__other__", *EMPLOYEE_POSITIONS)):
        raise EmployeeValidationError("position", "직책을 선택하세요.")
    from app.services.employee_roster_order import SORT_COLUMNS
    if (sort_by is not None and sort_by not in SORT_COLUMNS) or type(descending) is not bool:
        raise EmployeeValidationError("sort_by", "정렬 기준을 확인하세요.")
    return keyword
