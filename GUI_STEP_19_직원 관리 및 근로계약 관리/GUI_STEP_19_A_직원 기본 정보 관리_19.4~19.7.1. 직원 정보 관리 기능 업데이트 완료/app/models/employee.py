"""Employee records and validated service inputs, independent of Tkinter."""
from dataclasses import dataclass

EMPLOYEE_POSITIONS = ("아르바이트", "계약직", "정규직")
WORKPLACES = {
    "SS_GN1": "슈퍼스타코인 강남 1호점",
    "SS_GN2": "슈퍼스타코인 강남 2호점",
    "BT_GN1": "벌툰 강남 1호점",
    "BT_GN2": "벌툰 강남 2호점",
}
EMPLOYEE_STATUSES = frozenset({"ACTIVE", "INACTIVE", "RESIGNED"})


@dataclass(frozen=True)
class EmployeeInput:
    employee_code: str
    name: str
    hired_on: str                 # ISO YYYY-MM-DD
    phone: str | None = None
    position: str | None = None
    status: str = "ACTIVE"
    resigned_on: str | None = None
    workplace_code: str | None = None


@dataclass(frozen=True)
class Employee:
    employee_id: str
    branch_id: str
    branch_code: str
    employee_code: str
    name: str
    phone: str | None
    position: str | None
    hired_on: str
    resigned_on: str | None
    status: str
    created_at: int
    updated_at: int
    revision: int
    workplace_code: str | None = None
    deleted_at: int | None = None
    deleted_by: str | None = None

    def as_input(self):
        return EmployeeInput(self.employee_code, self.name, self.hired_on,
                             self.phone, self.position, self.status, self.resigned_on, self.workplace_code)


@dataclass(frozen=True)
class EmployeePage:
    items: tuple[Employee, ...]
    total: int
    limit: int
    offset: int


class EmployeeError(Exception):
    """Safe domain error; no submitted personal values or raw SQL errors."""


class EmployeeValidationError(EmployeeError):
    def __init__(self, field, message):
        self.field = field
        super().__init__(message)


class DuplicateEmployeeCode(EmployeeError):
    def __init__(self):
        super().__init__("이미 등록된 직원 사번입니다.")


class EmployeeNotFound(EmployeeError):
    def __init__(self):
        super().__init__("직원을 찾을 수 없습니다.")


class EmployeeConflict(EmployeeError):
    def __init__(self):
        super().__init__("직원 정보가 변경되었습니다. 다시 조회한 후 수정하세요.")


class EmployeeStateError(EmployeeError):
    pass


class EmployeeUnavailable(EmployeeError):
    pass
