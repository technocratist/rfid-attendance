"""Process-local sliding debounce; update only after successful DB commit."""
import math

class DuplicateGuard:
    def __init__(self):
        self._last = {}

    def is_duplicate(self, key, now, window):
        if not math.isfinite(now):
            raise ValueError('Invalid monotonic timestamp')
        previous = self._last.get(key)
        return previous is not None and 0 <= now - previous < window

    def remember(self, key, now):
        self._last[key] = now
