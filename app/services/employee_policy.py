"""Pure validation for new or edited employee information."""
from datetime import date
import re
import unicodedata

from app.models.employee import EMPLOYEE_STATUSES, EmployeeInput, EmployeeValidationError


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
    # Store a canonical searchable text representation; never cast to int.
    # Accept domestic and international numbers with spaces/hyphens/parentheses.
    unwrapped = re.sub(r"\(([0-9]+)\)", r"\1", value)
    if not re.fullmatch(r"\+?[0-9]+(?:[ -][0-9]+)*", unwrapped):
        raise EmployeeValidationError("phone", "전화번호는 숫자와 전화번호 구분 기호를 사용하세요.")
    digits = "".join(c for c in value if c in "0123456789")
    if not 7 <= len(digits) <= 15 or (value.startswith("+") and digits.startswith("0")):
        raise EmployeeValidationError("phone", "전화번호는 7~15자리의 유효한 형식을 입력하세요.")
    return ("+" if value.startswith("+") else "") + digits


def normalize_employee(data):
    if not isinstance(data, EmployeeInput):
        raise EmployeeValidationError("employee", "직원 정보 입력값이 필요합니다.")
    code = text(data.employee_code, "employee_code", 64)
    name = text(data.name, "name", 100)
    position = text(data.position, "position", 80, optional=True)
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
    return EmployeeInput(code, name, hired, phone, position, status, resigned)


def validate_search(keyword, status, limit, offset):
    keyword = text(keyword, "keyword", 100, optional=True) or ""
    if status is not None and (not isinstance(status, str) or status not in EMPLOYEE_STATUSES):
        raise EmployeeValidationError("status", "유효한 재직 상태를 선택하세요.")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise EmployeeValidationError("limit", "조회 수는 1~500이어야 합니다.")
    if type(offset) is not int or not 0 <= offset <= 2**31-1:
        raise EmployeeValidationError("offset", "조회 시작 위치가 올바르지 않습니다.")
    return keyword
