"""One serialized, bounded audio channel for button and result sounds."""
from collections import deque
from threading import Lock, Thread

from app.employee_gui.click_feedback import CLICK_FREQUENCY, CLICK_DURATION_MS, _windows_beep
from app.infrastructure.sound_player import play_sound


class OperationalFeedback:
    """Reuse CLI patterns without blocking Tk or mixing click/result beeps.

    Clicks are coalesced while busy. Result sounds have a bounded queue and
    are dropped with a warning if overloaded; attendance is never retried.
    """
    def __init__(self, *, enabled=True, player=play_sound, beep=_windows_beep,
                 thread_factory=Thread, warning=None, max_pending=8):
        if type(max_pending) is not int or max_pending < 1:
            raise ValueError("Invalid audio queue size")
        self.enabled, self.player, self.beep = enabled, player, beep
        self.thread_factory, self.warning = thread_factory, warning
        self.max_pending = max_pending
        self._lock, self._queue = Lock(), deque()
        self._busy = self._closed = self._failed = self._warning = self._overload = False
        self._thread = None

    def request(self):
        return self._submit(None)

    def request_result(self, outcome):
        return self._submit(outcome)

    def _submit(self, outcome):
        overflow = start = False
        with self._lock:
            if not self.enabled or self._closed or self._failed:
                return False
            if outcome is None and self._busy:
                return False
            if len(self._queue) >= self.max_pending:
                if not self._overload:
                    self._overload = self._warning = True
                    overflow = True
            else:
                self._queue.append(outcome)
                if not self._busy:
                    self._busy = start = True
                else:
                    return True
        if overflow:
            self._report("SOUND_QUEUE_FULL")
        if not start:
            return False
        try:
            thread = self.thread_factory(target=self._drain, daemon=True, name="attendance-audio")
            with self._lock:
                self._thread = thread
            thread.start()
            return True
        except Exception:
            self._fail()
            return False

    def _report(self, code):
        if self.warning is not None:
            try:
                self.warning(code)
            except Exception:
                pass

    def _fail(self):
        with self._lock:
            self._failed = True
            self._queue.clear()
            self._busy = False
            self._warning = not self._closed
        self._report("SOUND_UNAVAILABLE")

    def _drain(self):
        while True:
            with self._lock:
                if self._closed or not self._queue:
                    self._busy = False
                    return
                outcome = self._queue.popleft()
            try:
                if outcome is None:
                    self.beep(CLICK_FREQUENCY, CLICK_DURATION_MS)
                elif not self.player(outcome, enabled=True):
                    self._fail()
                    return
            except Exception:
                self._fail()
                return

    @property
    def busy(self):
        with self._lock:
            return self._busy

    def take_warning(self):
        with self._lock:
            warning, self._warning = self._warning, False
            return warning

    def close(self):
        with self._lock:
            self._closed = True
            self._queue.clear()
            self._warning = False

    def join(self, timeout=2):
        # Called after the Tk event loop closes, not by the window's close method.
        with self._lock:
            thread = self._thread
        if thread is not None:
            try:
                thread.join(timeout=timeout)
            except RuntimeError:
                pass
