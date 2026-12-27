"""Pure presentation and text-validation contracts for common dialogs."""
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from app.gui.styles import BLUE, DANGER, SUCCESS, NOTE_INK


class DialogKind(Enum):
    SAVE = "save"
    DELETE = "delete"
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class MessageSpec:
    title: str
    action: str
    accent: str
    variant: str = "primary"
    confirmation: bool = False

    @property
    def default_focus(self):
        # Confirmation must not default to the destructive/committing action.
        return "cancel" if self.confirmation else "accept"


MESSAGE_SPECS = {
    DialogKind.SAVE: MessageSpec("저장 확인", "저장", BLUE, confirmation=True),
    DialogKind.DELETE: MessageSpec("삭제 확인", "삭제", DANGER, "danger", True),
    DialogKind.INFO: MessageSpec("안내", "확인", BLUE),
    DialogKind.SUCCESS: MessageSpec("성공", "확인", SUCCESS),
    DialogKind.WARNING: MessageSpec("경고", "확인", NOTE_INK),
    DialogKind.ERROR: MessageSpec("오류", "확인", DANGER),
}


@dataclass(frozen=True)
class InputRules:
    required: bool = True
    max_length: int = 200
    strip: bool = True
    validator: Callable[[str], str | None] | None = None

    def __post_init__(self):
        if type(self.max_length) is not int or self.max_length < 1:
            raise ValueError("max_length must be a positive integer")
        if self.validator is not None and not callable(self.validator):
            raise TypeError("validator must be callable")


@dataclass(frozen=True)
class InputValidation:
    value: str
    error: str | None = None

    @property
    def valid(self):
        return self.error is None


def validate_input(raw: str, rules: InputRules) -> InputValidation:
    """Pure validation. Validators return None or a user-facing error string."""
    if not isinstance(raw, str):
        raise TypeError("input must be text")
    value = raw.strip() if rules.strip else raw
    if "\n" in raw or "\r" in raw:
        return InputValidation(value, "한 줄로 입력하세요.")
    if rules.required and not value.strip():
        return InputValidation(value, "값을 입력하세요.")
    if len(value) > rules.max_length:
        return InputValidation(value, f"{rules.max_length}자 이하로 입력하세요.")
    if rules.validator is not None:
        try:
            error = rules.validator(value)
            if error is not None and (not isinstance(error, str) or not error.strip()):
                raise ValueError("invalid validator result")
        except Exception:
            # Don't show exception contents or accidentally accept invalid data.
            return InputValidation(value, "입력값을 검증하지 못했습니다. 다시 확인하세요.")
        if error is not None:
            return InputValidation(value, error)
    return InputValidation(value)
