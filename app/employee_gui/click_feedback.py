"""Short, non-blocking UI selection sound; independent of DB result sounds."""
from threading import Lock, Thread

CLICK_FREQUENCY = 1400
CLICK_DURATION_MS = 55


def _windows_beep(frequency, duration):
    import winsound
    winsound.Beep(frequency, duration)


class ClickFeedback:
    """At most one short sound in flight. Rapid clicks are coalesced, not queued.

    The worker never touches Tk. On audio failure, disable further attempts;
    the UI thread can consume a single warning. Shutdown never waits on audio.
    """

    def __init__(self, *, enabled=True, beep=None, thread_factory=Thread):
        self._enabled = enabled
        self._beep = _windows_beep if beep is None else beep
        self._thread_factory = thread_factory
        self._lock = Lock()
        self._busy = False
        self._closed = False
        self._failed = False
        self._warning = False

    def request(self) -> bool:
        with self._lock:
            if not self._enabled or self._closed or self._busy or self._failed:
                return False
            self._busy = True
        try:
            self._thread_factory(target=self._play, daemon=True, name="attendance-click").start()
            return True
        except Exception:
            self._complete(failed=True)
            return False

    def _play(self):
        failed = False
        try:
            self._beep(CLICK_FREQUENCY, CLICK_DURATION_MS)
        except Exception:
            failed = True
        finally:
            self._complete(failed=failed)

    def _complete(self, *, failed):
        with self._lock:
            self._busy = False
            if failed:
                self._failed = True
                self._warning = not self._closed

    @property
    def busy(self):
        with self._lock:
            return self._busy

    def take_warning(self) -> bool:
        with self._lock:
            value = self._warning
            self._warning = False
            return value

    def close(self):
        with self._lock:
            self._closed = True
            self._warning = False
