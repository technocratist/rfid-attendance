"""Window-local USB HID UID framing. No global hooks, serial driver or DB."""
from dataclasses import dataclass
import time
import tkinter as tk

from app.infrastructure.rfid_reader import MAX_UID_LENGTH

MAX_GAP_SECONDS = 1.0
MAX_FRAME_SECONDS = 3.0

# Tk's state bits are backend-dependent. In Win32, Mod1 (0x8) is
# NumLock, not Alt. Win32 Alt uses 0x20000; Ctrl remains 0x4.
# Preserve the previous shortcut mask on other backends.
WIN32_SHORTCUT_MASK = 0x4 | 0x20000
OTHER_SHORTCUT_MASK = 0x4 | 0x8 | 0x20000


@dataclass(frozen=True)
class CardFrame:
    raw_uid: str
    intent: int | None
    error: str | None = None


class HIDBuffer:
    """A UID is indivisible from first character until its Enter terminator.

    Timing/overflow errors latch until Enter, so a suffix cannot be used as a UID.
    A frame remembers the selection generation at its first character.
    """
    def __init__(self, *, monotonic=time.monotonic, max_length=MAX_UID_LENGTH,
                 max_gap=MAX_GAP_SECONDS, max_frame=MAX_FRAME_SECONDS):
        self.clock = monotonic
        self.max_length, self.max_gap, self.max_frame = max_length, max_gap, max_frame
        self.reset()

    def reset(self):
        self._chars = []
        self.started = self.last = None
        self.intent = None
        self.error = None

    @property
    def pending(self):
        return self.started is not None

    def invalidate(self, reason="INTERRUPTED_FRAME"):
        if self.pending and self.error is None:
            self.error = reason

    def _check_time(self, now):
        if self.pending and (now < self.last or now-self.last > self.max_gap or
                             now-self.started > self.max_frame):
            self.invalidate("UID_FRAME_TIMEOUT")

    def feed(self, char: str, intent: int | None):
        now = self.clock()
        if not self.pending:
            self.started = now
            self.intent = intent
        else:
            self._check_time(now)
            if intent != self.intent:
                self.invalidate("INTENT_CHANGED")
        self.last = now
        if len(self._chars) >= self.max_length:
            self.invalidate("UID_TOO_LONG")
        elif self.error is None:
            self._chars.append(char)

    def enter(self, intent: int | None) -> CardFrame | None:
        if not self.pending:
            return None
        self._check_time(self.clock())
        if intent != self.intent:
            self.invalidate("INTENT_CHANGED")
        frame = CardFrame("".join(self._chars), self.intent, self.error)
        self.reset()
        return frame


class HIDInput:
    """Route printable keys and Return before widget/class bindings, in this window only."""
    _MODIFIERS = frozenset(("Shift_L","Shift_R","Control_L","Control_R","Alt_L","Alt_R",
                           "Meta_L","Meta_R","Super_L","Super_R","Caps_Lock","Num_Lock"))

    def __init__(self, root, *, intent, on_frame, buffer=None,
                 focus_widget=None, on_status=None, debug=None):
        self.root, self.intent, self.on_frame = root, intent, on_frame
        self.target = root if focus_widget is None else focus_widget
        self.on_status = on_status if on_status is not None else lambda _message: None
        self.debug = debug
        self.windowing_system = str(root.tk.call("tk", "windowingsystem"))
        self.shortcut_mask = (WIN32_SHORTCUT_MASK if self.windowing_system == "win32"
                              else OTHER_SHORTCUT_MASK)
        if self.debug:
            self.debug(f"HID BACKEND: {self.windowing_system} shortcut_mask=0x{self.shortcut_mask:x}")
        self._refocus_job = None
        self._direct_binding = None
        self.buffer = HIDBuffer() if buffer is None else buffer
        self.tag = f"EmployeeHID_{id(self)}"
        self._focus_job = None
        self._closed = False
        self._widgets = []
        self._key_binding = root.bind_class(self.tag, "<KeyPress>", self._key)
        self._attach(root)
        if self.target is not root:
            # Use a direct widget binding for the actual HID input field.
            # Do not install the class tag on it as well (double delivery).
            self._direct_binding = self.target.bind("<KeyPress>", self._key, add="+")
        self._focus_binding = root.bind("<FocusOut>", self._focus_out, add="+")
        self._unmap_binding = root.bind("<Unmap>", self._unmapped, add="+")

    def _attach(self, widget):
        tags = widget.bindtags()
        if widget is not self.target or self.target is self.root:
            widget.bindtags((self.tag,) + tuple(t for t in tags if t != self.tag))
            self._widgets.append(widget)
        for child in widget.winfo_children():
            self._attach(child)

    def focus(self):
        """Never force-focus another application; caller invokes from own UI click."""
        if self._closed:
            return
        self.target.focus_set()
        if self.target is not self.root and self._refocus_job is None:
            self._refocus_job = self.root.after_idle(self._confirm_focus)

    def _confirm_focus(self):
        self._refocus_job = None
        if self._closed:
            return
        try:
            active = self.root.focus_displayof()
            # Retry after Canvas mouse-release/native focus changes, without
            # stealing the keyboard from another application.
            if active is not None and active.winfo_toplevel() == self.root:
                if active is not self.target:
                    self.target.focus_set()
                if self.debug:
                    self.debug("FOCUS: GUI active")
            elif self.debug:
                self.debug("FOCUS: GUI inactive (click the RFID field)")
        except tk.TclError:
            pass

    def _key(self, event):
        if self._closed:
            return None
        key = event.keysym
        char = event.char
        state = int(event.state)
        is_enter = key in ("Return", "KP_Enter") or char in ("\r", "\n")
        if self.debug:
            # Deliberately omit the UID/actual character.
            kind = ("ENTER" if is_enter else "MODIFIER" if key in self._MODIFIERS
                    else "PRINTABLE" if len(char) == 1 and char.isprintable()
                    else "OTHER")
            self.debug(f"KEY {kind} state=0x{state:x} char_len={len(char)}")
        if key in self._MODIFIERS:
            return None
        # Preserve OS shortcuts, but never concatenate a partial UID across one.
        if state & self.shortcut_mask:
            self.buffer.invalidate()
            self.on_status("RFID 입력 무시: Ctrl/Alt 키 상태")
            return None
        if is_enter:
            frame = self.buffer.enter(self.intent())
            if frame is not None:
                self.on_status("RFID 입력 완료" if not frame.error else "RFID 입력 오류 · 다시 태그")
                self.on_frame(frame)
            else:
                self.on_status("Enter 수신 · UID 문자 없음")
            return "break"
        # Some keypad/Windows input layouts omit event.char. Only recover
        # unambiguous ASCII numeric keysyms; never guess navigation keys.
        if not char and len(key) == 1 and key in "0123456789":
            char = key
        elif not char and key.startswith("KP_") and key[3:] in tuple("0123456789"):
            char = key[3:]
        # Space alone retains the Canvas's intentional keyboard activation.
        if key == "space" and not self.buffer.pending:
            return None
        if len(char) == 1 and char.isprintable():
            first = not self.buffer.pending
            self.buffer.feed(char, self.intent())
            if first:
                self.on_status("RFID 문자 수신 중 · Enter 대기")
            return "break"
        if self.buffer.pending:
            self.buffer.invalidate()
            self.on_status("RFID 입력 중단 · Enter 대기")
        return None

    def _focus_out(self, _event):
        if self._focus_job is None and not self._closed:
            self._focus_job = self.root.after_idle(self._check_focus)

    def _check_focus(self):
        self._focus_job = None
        try:
            focus = self.root.focus_displayof()
            if focus is None or focus.winfo_toplevel() != self.root:
                self.buffer.invalidate()
        except tk.TclError:
            self.buffer.invalidate()

    def _unmapped(self, event):
        if event.widget == self.root:
            self.buffer.invalidate()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.buffer.reset()
        if self._refocus_job is not None:
            self.root.after_cancel(self._refocus_job)
            self._refocus_job = None
        if self._direct_binding is not None:
            self.target.unbind("<KeyPress>", self._direct_binding)
            self._direct_binding = None
        if self._focus_job is not None:
            self.root.after_cancel(self._focus_job)
            self._focus_job = None
        self.root.unbind("<FocusOut>", self._focus_binding)
        self.root.unbind("<Unmap>", self._unmap_binding)
        self.root.unbind_class(self.tag, "<KeyPress>")
        if self._key_binding:
            self.root.deletecommand(self._key_binding)
        for widget in self._widgets:
            try:
                widget.bindtags(tuple(t for t in widget.bindtags() if t != self.tag))
            except tk.TclError:
                pass
