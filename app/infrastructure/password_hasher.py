"""Versioned scrypt password storage.

Keep scrypt-v1 byte-compatible with all existing accounts. Stored cost fields
are an exact format identifier, never untrusted inputs to the KDF. No database,
GUI, logging, or plaintext serialization belongs in this module.
"""
import hashlib
import hmac
import secrets
import unicodedata

from app.models.auth import PasswordPolicyError, AuthUnavailable

MIN_LENGTH = 15
MAX_LENGTH = 128

# Existing v1 settings. Do not change them without a new version/migration.
N, R, P = 2**15, 8, 3
MAX_MEMORY = 64 * 1024 * 1024
SALT_BYTES = 16
DIGEST_BYTES = 32
PREFIX = f"scrypt-v1${N}${R}${P}"
ENCODED_LENGTH = len(PREFIX) + 2 + 2 * SALT_BYTES + 2 * DIGEST_BYTES

_FORMAT_ERROR = "지원하지 않는 관리자 비밀번호 저장 형식입니다. 운영자 확인이 필요합니다."
_KDF_ERROR = "비밀번호 해싱 기능을 사용할 수 없습니다. Python 환경을 확인하세요."
_RANDOM_ERROR = "안전한 비밀번호 해싱 난수를 생성할 수 없습니다. Python 환경을 확인하세요."


def _normalized(value: str) -> str:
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


def validate_new_password(value: str) -> str:
    """Retain Unicode NFC and exact whitespace/case policy from existing v1."""
    normalized = _normalized(value)
    if len(normalized) < MIN_LENGTH or not normalized.strip():
        raise PasswordPolicyError("비밀번호는 공백만으로 구성하지 말고 15~128자로 설정하세요.")
    return normalized


def _new_salt() -> bytes:
    try:
        salt = secrets.token_bytes(SALT_BYTES)
    except (AttributeError, TypeError, ValueError, OSError, RuntimeError, MemoryError):
        raise AuthUnavailable(_RANDOM_ERROR) from None
    # No weaker RNG, constant salt, or shorter salt fallback on an error.
    if not isinstance(salt, bytes) or len(salt) != SALT_BYTES:
        raise AuthUnavailable(_RANDOM_ERROR)
    return salt


def _derive(value: str, salt: bytes) -> bytes:
    try:
        digest = hashlib.scrypt(value.encode("utf-8"), salt=salt, n=N, r=R, p=P,
                                dklen=DIGEST_BYTES, maxmem=MAX_MEMORY)
    except (AttributeError, TypeError, ValueError, OSError, RuntimeError, MemoryError):
        # Backend errors must not expose input, salt, derived keys or raw diagnostics.
        raise AuthUnavailable(_KDF_ERROR) from None
    if not isinstance(digest, bytes) or len(digest) != DIGEST_BYTES:
        raise AuthUnavailable(_KDF_ERROR)
    return digest


def hash_password(value: str) -> str:
    """Generate a fresh 128-bit salt and an encoded scrypt-v1 credential."""
    normalized = validate_new_password(value)
    salt = _new_salt()
    digest = _derive(normalized, salt)
    return f"{PREFIX}${salt.hex()}${digest.hex()}"


def _parse(encoded: str) -> tuple[bytes, bytes]:
    """Accept only canonical, fixed-size v1 values; never run the KDF here."""
    # The exact size check also prevents processing arbitrarily large DB values.
    if not isinstance(encoded, str) or len(encoded) != ENCODED_LENGTH:
        raise AuthUnavailable(_FORMAT_ERROR)
    if not encoded.startswith(PREFIX + "$"):
        raise AuthUnavailable(_FORMAT_ERROR)
    payload = encoded[len(PREFIX) + 1:]
    salt_hex, separator, digest_hex = payload.partition("$")
    if not separator or len(salt_hex) != 2 * SALT_BYTES or len(digest_hex) != 2 * DIGEST_BYTES:
        raise AuthUnavailable(_FORMAT_ERROR)
    try:
        salt, digest = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
    except ValueError:
        raise AuthUnavailable(_FORMAT_ERROR) from None
    # fromhex is permissive (uppercase and whitespace). Storage is deliberately
    # canonical lower-case ASCII; no alternate spellings or injected parameters.
    if (len(salt) != SALT_BYTES or len(digest) != DIGEST_BYTES
            or salt.hex() != salt_hex or digest.hex() != digest_hex):
        raise AuthUnavailable(_FORMAT_ERROR)
    return salt, digest


def check_hash_format(encoded: str) -> None:
    """Syntax validation only; not proof that a hash represents any password."""
    _parse(encoded)


def verify_password(value: str, encoded: str) -> bool:
    """Wrong/invalid input => False; corrupt storage or backend => AuthUnavailable."""
    salt, expected = _parse(encoded)
    try:
        normalized = validate_new_password(value)
    except PasswordPolicyError:
        return False
    actual = _derive(normalized, salt)
    # Constant-length bytes comparison without content-based short circuiting.
    try:
        return hmac.compare_digest(actual, expected)
    except (AttributeError, TypeError, ValueError, OSError, RuntimeError, MemoryError):
        raise AuthUnavailable(_KDF_ERROR) from None
