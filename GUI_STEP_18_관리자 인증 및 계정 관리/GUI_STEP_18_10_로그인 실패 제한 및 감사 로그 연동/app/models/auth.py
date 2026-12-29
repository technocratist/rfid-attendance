"""Administrator account and authentication models."""
from dataclasses import dataclass, field

ADMIN_USERNAME = "admin"
SUPER_ADMIN = "SUPER_ADMIN"
ADMIN = "ADMIN"


def can_manage_accounts(role):
    # None exists only in the legacy v1 compatibility API.
    return role is None or role == SUPER_ADMIN
MAX_FAILURES = 5
LOCK_SECONDS = 300
DEFAULT_IDLE_TIMEOUT_SECONDS = 15 * 60
MAX_IDLE_TIMEOUT_SECONDS = 24 * 60 * 60


def validate_idle_timeout_seconds(value):
    if type(value) is not int or not 1 <= value <= MAX_IDLE_TIMEOUT_SECONDS:
        raise ValueError("관리자 유휴 만료 시간은 1~86400초의 정수여야 합니다.")
    return value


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


class SessionExpired(SessionRequired):
    def __init__(self):
        super().__init__("일정 시간 사용하지 않아 자동 로그아웃되었습니다. 다시 로그인하세요.")


class AdminAccountError(AuthError):
    """Safe account persistence errors; no identifiers or secrets in messages."""


class AdminPermissionDenied(AdminAccountError):
    def __init__(self):
        super().__init__("최고 관리자 권한이 필요합니다.")


class SuperAdminProtected(AdminAccountError):
    def __init__(self):
        super().__init__("최고 관리자 계정은 비활성화하거나 삭제할 수 없습니다.")


class RegistrationClosed(AdminAccountError):
    def __init__(self):
        super().__init__("최초 관리자 등록은 이미 종료되었습니다. 기존 관리자에게 문의하세요.")


class RegistrationInputError(AdminAccountError):
    """An input error with a stable field name for future GUI feedback."""

    def __init__(self, field: str, message: str):
        self.field = field
        super().__init__(message)


class PasswordConfirmationError(PasswordPolicyError):
    def __init__(self):
        super().__init__("비밀번호 확인이 일치하지 않습니다.")


class DuplicateAdminUsername(AdminAccountError):
    def __init__(self):
        super().__init__("이미 사용 중인 관리자 아이디입니다.")


class AdminAccountNotFound(AdminAccountError):
    def __init__(self):
        super().__init__("관리자 계정을 찾을 수 없습니다.")


class AdminAccountConflict(AdminAccountError):
    def __init__(self):
        super().__init__("관리자 계정 정보가 충돌합니다. 다시 조회하세요.")


class AdminAccountNotUsable(AdminAccountError):
    def __init__(self):
        super().__init__("지원되는 아이디와 비밀번호 저장 형식을 갖춘 계정만 활성화할 수 있습니다.")


class LastActiveAdminError(AdminAccountError):
    def __init__(self):
        super().__init__("마지막 활성 관리자 계정은 비활성화할 수 없습니다.")


@dataclass(frozen=True)
class AdminAccount:
    """Public account metadata: no credential/hash fields."""
    admin_id: str
    username: str
    display_name: str
    is_active: bool
    created_at: int
    updated_at: int
    role: str | None = None
    deleted_at: int | None = None
    deleted_by: str | None = None


@dataclass(frozen=True, repr=False)
class AdminAccountCredential:
    """Authentication-only projection; never pass to a GUI or serialize."""
    account: AdminAccount
    password_hash: str


@dataclass(frozen=True, repr=False)
class AdminCredential:
    admin_id: str
    password_hash: str
    display_name: str
    is_active: bool


@dataclass(frozen=True)
class AdminSession:
    """Public, immutable, process-local identity snapshot; no password or token."""
    admin_id: str
    display_name: str
    branch_id: str
    username: str = ""
    authenticated_at: int | None = None
    role: str | None = None
    # Audit correlation only, never a login credential or transferable token.
    audit_session_id: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class AuthThrottle:
    failures: int = 0
    locked_until: int = 0
