"""Internal singleton administrator authentication models."""
from dataclasses import dataclass

ADMIN_USERNAME = "admin"
MAX_FAILURES = 5
LOCK_SECONDS = 300


class AuthError(RuntimeError):
    """Safe user-facing message, never contains submitted credentials."""


class AuthUnavailable(AuthError):
    pass


class AuthSetupRequired(AuthError):
    pass


class InvalidPassword(AuthError):
    pass


class PasswordPolicyError(AuthError):
    pass


class LoginLocked(AuthError):
    def __init__(self, seconds):
        self.seconds = max(1, int(seconds))
        super().__init__(f"로그인 시도 제한 중입니다. {self.seconds}초 후 다시 시도하세요.")


class SessionRequired(AuthError):
    pass


@dataclass(frozen=True, repr=False)
class AdminCredential:
    admin_id: str
    password_hash: str
    display_name: str
    is_active: bool


@dataclass(frozen=True)
class AdminSession:
    admin_id: str
    display_name: str
    branch_id: str


@dataclass(frozen=True)
class AuthThrottle:
    failures: int = 0
    locked_until: int = 0
