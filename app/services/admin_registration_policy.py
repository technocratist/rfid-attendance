"""Pure validation for new administrator registration; no database or Tk."""
import re
import unicodedata

from app.infrastructure.password_hasher import MAX_LENGTH, validate_new_password
from app.models.auth import RegistrationInputError, PasswordConfirmationError

MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 32
MAX_DISPLAY_NAME_LENGTH = 50
_USERNAME = re.compile(
    rf"[A-Za-z0-9][A-Za-z0-9_.-]{{{MIN_USERNAME_LENGTH-1},{MAX_USERNAME_LENGTH-1}}}",
    re.ASCII,
)


def normalize_username(value: str) -> str:
    """Use a canonical ASCII ID matching the existing SQLite NOCASE constraint."""
    if not isinstance(value, str) or len(value) > 128 or not value.isprintable():
        raise RegistrationInputError("username", "아이디는 영문·숫자로 시작하는 3~32자로 입력하세요. (._- 허용)")
    trimmed = value.strip(" ")
    if _USERNAME.fullmatch(trimmed) is None:
        raise RegistrationInputError("username", "아이디는 영문·숫자로 시작하는 3~32자로 입력하세요. (._- 허용)")
    return trimmed.lower()


def normalize_display_name(value: str) -> str:
    # Bound the pre-normalized input as well. Reject line breaks, controls,
    # invisible formatting characters and unpaired surrogates (no silent removal).
    if not isinstance(value, str) or len(value) > 256 or not value.isprintable():
        raise RegistrationInputError("display_name", "관리자 이름은 표시 가능한 문자 1~50자로 입력하세요.")
    normalized = unicodedata.normalize("NFC", value).strip()
    if not 1 <= len(normalized) <= MAX_DISPLAY_NAME_LENGTH or not normalized.isprintable():
        raise RegistrationInputError("display_name", "관리자 이름은 표시 가능한 문자 1~50자로 입력하세요.")
    return normalized


def validate_registration_password(password: str, confirmation: str) -> str:
    """Keep existing password/KDF policy; confirmation compares exact input.

    Do not trim or case-fold password input, and do not retain it in a DTO.
    """
    normalized = validate_new_password(password)
    if not isinstance(confirmation, str) or len(confirmation) > MAX_LENGTH or password != confirmation:
        raise PasswordConfirmationError()
    return normalized
