"""Versioned, fixed-cost scrypt password storage (no third-party dependency)."""
import hashlib
import hmac
import secrets
import unicodedata

from app.models.auth import PasswordPolicyError, AuthUnavailable

MIN_LENGTH = 15
MAX_LENGTH = 128
N, R, P = 2**15, 8, 3
MAX_MEMORY = 64 * 1024 * 1024
PREFIX = f"scrypt-v1${N}${R}${P}"


def _normalized(value):
    if not isinstance(value, str) or len(value) > MAX_LENGTH:
        raise PasswordPolicyError("비밀번호는 15~128자로 입력하세요.")
    normalized = unicodedata.normalize("NFC", value)
    if len(normalized) > MAX_LENGTH:
        raise PasswordPolicyError("비밀번호는 15~128자로 입력하세요.")
    try:
        normalized.encode("utf-8")
    except UnicodeEncodeError:
        raise PasswordPolicyError("지원하지 않는 비밀번호 문자입니다.") from None
    return normalized


def validate_new_password(value):
    normalized = _normalized(value)
    if len(normalized) < MIN_LENGTH or not normalized.strip():
        raise PasswordPolicyError("비밀번호는 공백만으로 구성하지 말고 15~128자로 설정하세요.")
    return normalized


def _derive(value, salt):
    try:
        return hashlib.scrypt(value.encode("utf-8"), salt=salt, n=N, r=R, p=P,
                              dklen=32, maxmem=MAX_MEMORY)
    except (AttributeError, ValueError, OSError):
        raise AuthUnavailable("비밀번호 암호화 기능을 사용할 수 없습니다. Python 환경을 확인하세요.") from None


def hash_password(value):
    normalized = validate_new_password(value)
    salt = secrets.token_bytes(16)
    return f"{PREFIX}${salt.hex()}${_derive(normalized, salt).hex()}"


def _parse(encoded):
    try:
        if not isinstance(encoded, str) or len(encoded) > 160:
            raise ValueError
        prefix, salt_hex, digest_hex = encoded.rsplit("$", 2)
        if prefix != PREFIX or len(salt_hex) != 32 or len(digest_hex) != 64:
            raise ValueError
        salt, digest = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if salt.hex() != salt_hex or digest.hex() != digest_hex:
            raise ValueError
        return salt, digest
    except (ValueError, AttributeError):
        raise AuthUnavailable("지원하지 않는 관리자 비밀번호 저장 형식입니다. 운영자 확인이 필요합니다.") from None


def check_hash_format(encoded):
    _parse(encoded)


def verify_password(value, encoded):
    salt, expected = _parse(encoded)
    try:
        normalized = _normalized(value)
    except PasswordPolicyError:
        return False
    if len(normalized) < MIN_LENGTH or not normalized.strip():
        return False
    return hmac.compare_digest(_derive(normalized, salt), expected)
