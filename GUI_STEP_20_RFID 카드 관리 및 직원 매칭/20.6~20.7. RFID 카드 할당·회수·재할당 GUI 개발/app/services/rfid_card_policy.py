"""Share the reader's canonical UID policy without capturing scan events."""
from app.infrastructure.rfid_reader import normalize_uid, validate_uid
from app.models.rfid_card import (
    CARD_STATUSES, LIVE_CARD_STATUSES, RfidCardInput, RfidCardValidationError,
)


def text(value, field, maximum, *, optional=False):
    if not isinstance(value, str):
        raise RfidCardValidationError(field, "문자열을 입력하세요.")
    value = value.strip()
    if (not value and not optional) or len(value) > maximum or not all(c.isprintable() for c in value):
        raise RfidCardValidationError(field, f"유효한 {maximum}자 이내 문자열을 입력하세요.")
    return value


def uid_value(value):
    # Same normalization and validation as actual CLI/GUI RFID input.
    if not isinstance(value, str):
        raise RfidCardValidationError("uid", "카드 UID는 문자열로 입력하세요.")
    normalized = normalize_uid(value)
    if not validate_uid(normalized):
        raise RfidCardValidationError("uid", "카드 UID는 ASCII 16진수 문자 1~128자리여야 합니다.")
    return normalized


def status_value(value, *, initial=False):
    allowed = LIVE_CARD_STATUSES if initial else CARD_STATUSES
    if not isinstance(value, str) or value not in allowed:
        raise RfidCardValidationError("status", "유효한 카드 상태를 선택하세요.")
    return value


def registration(data):
    if not isinstance(data, RfidCardInput):
        raise RfidCardValidationError("card", "카드 등록 정보가 필요합니다.")
    return RfidCardInput(uid_value(data.uid), text(data.card_number, "card_number", 64),
                         status_value(data.status, initial=True))


def pagination(limit, offset):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise RfidCardValidationError("limit", "조회 수는 1~500이어야 합니다.")
    if type(offset) is not int or not 0 <= offset <= 2**31-1:
        raise RfidCardValidationError("offset", "조회 시작 위치가 올바르지 않습니다.")


def registry_filters(keyword, status, assigned, limit, offset):
    pagination(limit, offset)
    if status is not None:
        status_value(status)
    if assigned is not None and type(assigned) is not bool:
        raise RfidCardValidationError("assigned", "할당 여부를 선택하세요.")
    return text(keyword, "keyword", 128, optional=True)


def employment_block_reason(employee, today):
    """Shared eligibility rule for employee lookup and live assignment."""
    if (employee.status!="ACTIVE" or employee.hired_on>today
            or employee.resigned_on is not None and employee.resigned_on<today):
        return "현재 재직 중인 직원에게만 카드를 할당할 수 있습니다."
    return None


def candidate_block_reason(employee, today):
    """UI preview only; mutations must check current DB data under write lock."""
    blocked = employment_block_reason(employee,today)
    if blocked is not None:
        return blocked
    if employee.open_attendance:
        return "미종료 근무 기록을 먼저 처리하세요."
    if employee.current_card_id is not None:
        return "직원에게 이미 회수되지 않은 카드가 있습니다."
    return None
