"""Bounded, in-memory screen log. No Tkinter, database or file I/O."""
from collections import deque
from dataclasses import dataclass
import time
import unicodedata

from app.infrastructure.system_clock import local_datetime


LOG_LEVELS = frozenset(("info", "check_in", "check_out", "warning", "error"))
DEFAULT_MAX_ENTRIES = 200


@dataclass(frozen=True)
class LogEntry:
    stamp: str
    message: str
    level: str

    @property
    def line(self) -> str:
        return f"[{self.stamp}]  {self.message}"


def make_entry(message: str, *, level: str = "info", timestamp: int | None = None) -> LogEntry:
    """One physical log line per event. Timestamp is UTC epoch, displayed in KST."""
    if not isinstance(level, str) or level not in LOG_LEVELS:
        raise ValueError("Unknown screen log level")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Screen log message must be nonempty text")
    if timestamp is None:
        timestamp = int(time.time())
    if type(timestamp) is not int:
        raise ValueError("Screen log timestamp must be integer epoch seconds")
    # Do not interpret raw control characters or create extra physical log lines.
    clean = "".join(c if not unicodedata.category(c).startswith("C") else "?"
                    for c in message)
    stamp = local_datetime(timestamp).strftime("%Y-%m-%d %H:%M:%S")
    return LogEntry(stamp, clean, level)


class LogBuffer:
    def __init__(self, max_entries: int = DEFAULT_MAX_ENTRIES):
        if type(max_entries) is not int or max_entries <= 0:
            raise ValueError("max_entries must be a positive integer")
        self._entries: deque[LogEntry] = deque(maxlen=max_entries)

    @property
    def max_entries(self) -> int:
        return self._entries.maxlen

    @property
    def entries(self) -> tuple[LogEntry, ...]:
        return tuple(self._entries)

    def append(self, message: str, *, level: str = "info",
               timestamp: int | None = None) -> tuple[LogEntry, bool]:
        """Return the new entry and whether the oldest entry was discarded."""
        entry = make_entry(message, level=level, timestamp=timestamp)
        evicted = len(self._entries) == self.max_entries
        self._entries.append(entry)
        return entry, evicted
