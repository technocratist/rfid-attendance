"""STEP 20.1: administrative card data, independent of UI and hardware."""
from dataclasses import dataclass, field

# Persisted ENABLED/DISABLED values are retained for attendance compatibility.
INCIDENT_STATUSES = frozenset({"LOST", "DAMAGED", "DEFECTIVE"})
CARD_STATUSES = frozenset({"ENABLED", "DISABLED", "RETIRED"}) | INCIDENT_STATUSES
CARD_STATUS_LABELS = {"ENABLED":"사용 가능","DISABLED":"비활성","LOST":"분실",
                      "DAMAGED":"파손","DEFECTIVE":"불량","RETIRED":"폐기"}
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
    uid_visible: bool = False


@dataclass(frozen=True)
class CardAssignmentPage:
    items: tuple[CardAssignment, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class AssignmentEmployee:
    """Minimal employee lookup projection for card assignment; no phone/PII extras."""
    employee_id: str
    employee_code: str
    name: str = field(repr=False)
    workplace_code: str | None
    status: str
    hired_on: str
    resigned_on: str | None
    revision: int
    current_card_id: str | None
    current_card_number: str | None
    current_card_status: str | None
    open_attendance: bool


@dataclass(frozen=True)
class AssignmentEmployeePage:
    items: tuple[AssignmentEmployee, ...]
    total: int
    limit: int
    offset: int
    today: str


@dataclass(frozen=True)
class AssignmentTarget:
    """Fresh, branch-scoped snapshot of the selected card and its current holder."""
    card: RfidCard
    assignment: CardAssignment | None
    employee_code: str | None = field(repr=False)
    employee_name: str | None = field(repr=False)
    workplace_code: str | None
    assigned_by_label: str | None = field(repr=False)
    open_attendance: bool


@dataclass(frozen=True)
class CardIncident:
    incident_id: str
    branch_id: str
    card_id: str
    assignment_id: str | None
    status: str
    reported_at: int
    reported_by: str
    reason: str = field(repr=False)
    replacement_assignment_id: str | None = None


@dataclass(frozen=True)
class CardIncidentTarget:
    target: AssignmentTarget
    incident: CardIncident | None
    employee_code: str | None = field(repr=False)
    employee_name: str | None = field(repr=False)
    replacement_possible: bool = False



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


class RfidCardPermissionDenied(RfidCardError):
    def __init__(self):
        super().__init__("전체 카드 UID 조회·검색·복사는 최고 관리자만 가능합니다.")


class RfidCardUnavailable(RfidCardError):
    pass


def mask_uid(uid):
    """Do not expose a complete short UID or its leading characters."""
    if not isinstance(uid, str) or not uid:
        return "—"
    uid = uid.strip()
    return "****" + uid[-4:] if len(uid) > 4 else "****"


@dataclass(frozen=True)
class EmployeeCardSummary:
    card_id: str
    card_number: str
    masked_uid: str
    status: str


@dataclass(frozen=True)
class CardHistoryItem:
    assignment: CardAssignment
    card: EmployeeCardSummary
    employee_code: str
    employee_name: str = field(repr=False)
    assigned_by_label: str
    returned_by_label: str
    assignment_event: str | None


@dataclass(frozen=True)
class CardHistoryPage:
    items: tuple[CardHistoryItem, ...]
    total: int
    limit: int
    offset: int
