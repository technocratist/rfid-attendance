"""Local time sampling and monotonic consistency checks (no network access)."""
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
import math
import time

KST = timezone(timedelta(hours=9), name="KST")
DEFAULT_DRIFT_SECONDS = 5


def capture_clock() -> tuple[int, float]:
    """Capture UTC epoch seconds and monotonic seconds at input reception."""
    return int(time.time()), time.monotonic()


def local_datetime(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, tz=KST)


def today_kst():
    """Current calendar date in the same time zone as attendance/audit displays."""
    return datetime.now(KST).date()


@dataclass(frozen=True)
class ClockDecision:
    quality: str = "LOCAL"
    reason: str | None = None


class ClockMonitor:
    """Detect changes against startup and previous sample; latch until restart.

    Does not establish absolute UTC correctness.
    """
    def __init__(self, wall: int | None = None, monotonic: float | None = None,
                 *, tolerance: int = DEFAULT_DRIFT_SECONDS):
        if (wall is None) != (monotonic is None):
            raise ValueError("Both baseline values are required")
        if wall is None:
            wall, monotonic = capture_clock()
        if not math.isfinite(monotonic) or type(tolerance) is not int or tolerance <= 0:
            raise ValueError("Invalid clock baseline or tolerance")
        self.anchor = self.previous = (wall, monotonic)
        self.tolerance = tolerance
        self.reason = None

    def inspect(self, wall: int, monotonic: float) -> ClockDecision:
        if not math.isfinite(monotonic):
            raise ValueError("Invalid monotonic timestamp")
        if self.reason:
            return ClockDecision("SUSPECT", self.reason)
        last_wall, last_mono = self.previous
        base_wall, base_mono = self.anchor
        if monotonic < last_mono:
            self.reason = "MONOTONIC_REVERSED"
        elif wall < last_wall:
            self.reason = "CLOCK_REVERSED"
        elif (abs((wall - base_wall) - (monotonic - base_mono)) > self.tolerance
              or abs((wall - last_wall) - (monotonic - last_mono)) > self.tolerance):
            self.reason = "CLOCK_DRIFT"
        self.previous = (wall, monotonic)
        return ClockDecision("SUSPECT", self.reason) if self.reason else ClockDecision()
