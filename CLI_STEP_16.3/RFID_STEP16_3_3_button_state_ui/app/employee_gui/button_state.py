"""Pure one-shot attendance intent state. It never reads/writes attendance data."""
from dataclasses import dataclass
from enum import Enum
from typing import Literal
import math
import time

EmployeeAction = Literal["CHECK_IN", "CHECK_OUT"]


class ButtonState(str, Enum):
    IDLE = "IDLE"
    CHECK_IN_SELECTED = "CHECK_IN_SELECTED"
    CHECK_OUT_SELECTED = "CHECK_OUT_SELECTED"
    PROCESSING = "PROCESSING"


@dataclass(frozen=True)
class ProcessingRequest:
    """One consumed selection. Match by identity when finishing the request."""
    action: EmployeeAction
    sequence: int


class SelectionState:
    def __init__(self, *, timeout_seconds: float = 10.0, monotonic=time.monotonic):
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
            raise ValueError("Selection timeout must be positive and finite")
        self.timeout_seconds = float(timeout_seconds)
        self._clock = monotonic
        self.state = ButtonState.IDLE
        self.deadline: float | None = None
        self.request: ProcessingRequest | None = None
        self._sequence = 0

    @property
    def selected_action(self) -> EmployeeAction | None:
        if self.state == ButtonState.CHECK_IN_SELECTED:
            return "CHECK_IN"
        if self.state == ButtonState.CHECK_OUT_SELECTED:
            return "CHECK_OUT"
        return None

    def _now(self) -> float:
        now = self._clock()
        if not math.isfinite(now):
            raise ValueError("Invalid monotonic time")
        return now

    def remaining(self) -> float | None:
        return None if self.deadline is None else max(0.0, self.deadline - self._now())

    def expire(self) -> bool:
        if self.deadline is not None and self._now() >= self.deadline:
            return self.cancel()
        return False

    def cancel(self) -> bool:
        if self.selected_action is None:
            return False
        self.state = ButtonState.IDLE
        self.deadline = None
        return True

    def click(self, action: EmployeeAction) -> str:
        if action not in ("CHECK_IN", "CHECK_OUT"):
            raise ValueError("Expected CHECK_IN or CHECK_OUT")
        if self.state == ButtonState.PROCESSING:
            return "BLOCKED"
        self.expire()
        if self.selected_action == action:
            self.cancel()
            return "CANCELLED"
        deadline = self._now() + self.timeout_seconds
        self.state = (ButtonState.CHECK_IN_SELECTED if action == "CHECK_IN"
                      else ButtonState.CHECK_OUT_SELECTED)
        self.deadline = deadline
        return "SELECTED"

    def begin_processing(self) -> ProcessingRequest | None:
        self.expire()
        action = self.selected_action
        if action is None:
            return None
        self._sequence += 1
        self.request = ProcessingRequest(action, self._sequence)
        self.state = ButtonState.PROCESSING
        self.deadline = None
        return self.request

    def finish_processing(self, request: ProcessingRequest) -> bool:
        if self.state != ButtonState.PROCESSING or request is not self.request:
            return False
        self.request = None
        self.state = ButtonState.IDLE
        self.deadline = None
        return True
