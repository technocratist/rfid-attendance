"""CLI와 GUI가 공유하는 UID 처리. 장비나 DB에 직접 접근하지 않는다."""
import re
from app.infrastructure.system_clock import capture_clock
from app.models.rfid_input import RFIDInput, InputSource

MAX_UID_LENGTH = 128


def normalize_uid(raw_uid: str) -> str:
    """앞뒤 ASCII 공백 제거, ASCII 영문 대문자화. 앞자리 0 유지."""
    value = raw_uid.strip(' \t\r\n')
    return value.upper() if value.isascii() else value


def validate_uid(uid: str) -> bool:
    """초기 정책: ASCII 16진수 문자 1~128자리만 허용."""
    return re.fullmatch(r'[0-9A-F]{1,128}', uid) is not None


def parse_rfid_input(raw_uid: str, *, input_source: InputSource) -> RFIDInput:
    """유효하지 않은 입력도 원본과 사유를 반환하여 향후 감사 기록 지원."""
    if input_source not in ('HID', 'MANUAL_TEST'):
        raise ValueError('Unsupported input source')
    tagged_at, monotonic = capture_clock()
    uid = normalize_uid(raw_uid)
    valid = validate_uid(uid)
    return RFIDInput(raw_uid, uid if valid else None, tagged_at, monotonic,
                     input_source, None if valid else 'INVALID_UID_FORMAT')
