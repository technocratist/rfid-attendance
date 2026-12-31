"""STEP 20.1: administrative card data, independent of UI and hardware."""
from dataclasses import dataclass, field

# Persisted v1-v7 values; do not rename them in the attendance path.
CARD_STATUSES = frozenset({"ENABLED", "DISABLED", "LOST", "RETIRED"})
LIVE_CARD_STATUSES = frozenset({"ENABLED", "DISABLED"})


@dataclass(frozen=True)
class RfidCardInput:
    uid: str = field(repr=False)
    card_number: str
    status: str = "ENABLED"


@dataclass(frozen=True)
class RfidCard:
    card_id: str
    branch_id: str
    uid: str = field(repr=False)
    card_number: str
    status: str
    created_at: int
    updated_at: int


@dataclass(frozen=True)
class CardAssignment:
    assignment_id: str
    branch_id: str
    card_id: str
    employee_id: str
    assigned_at: int
    returned_at: int | None
    assigned_by: str
    returned_by: str | None
    return_reason: str | None = field(repr=False)


@dataclass(frozen=True)
class CardRegistryItem:
    card: RfidCard
    assignment: CardAssignment | None
    employee_code: str | None = field(repr=False)
    employee_name: str | None = field(repr=False)
    workplace_code: str | None
    employee_status: str | None
    display_status: str


@dataclass(frozen=True)
class CardRegistryPage:
    items: tuple[CardRegistryItem, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class CardAssignmentPage:
    items: tuple[CardAssignment, ...]
    total: int
    limit: int
    offset: int


class RfidCardError(Exception):
    """Safe business error; do not include raw UID, employee info or SQL."""


class RfidCardValidationError(RfidCardError):
    def __init__(self, field, message):
        self.field = field
        super().__init__(message)


class RfidCardNotFound(RfidCardError):
    def __init__(self):
        super().__init__("카드를 찾을 수 없습니다.")


class DuplicateCardUID(RfidCardError):
    def __init__(self):
        super().__init__("해당 지점에 이미 등록된 카드 UID입니다.")


class DuplicateCardNumber(RfidCardError):
    def __init__(self):
        super().__init__("해당 지점에 사용 중인 동일 카드 관리 번호가 있습니다.")


class RfidCardConflict(RfidCardError):
    def __init__(self):
        super().__init__("카드 또는 할당 정보가 변경되었습니다. 다시 조회하세요.")


class CardStateError(RfidCardError):
    pass


class CardAssignmentError(RfidCardError):
    pass


class RfidCardUnavailable(RfidCardError):
    pass
