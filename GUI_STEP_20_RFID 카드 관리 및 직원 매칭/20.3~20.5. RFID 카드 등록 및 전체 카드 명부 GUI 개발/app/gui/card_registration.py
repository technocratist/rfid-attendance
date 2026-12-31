"""STEP 20.3: registration-only HID capture and shared attendance lock.

A USB keyboard-wedge reader cannot be distinguished from a regular keyboard.
No global keyboard hook, attendance service call, or automatic DB write.
"""
from contextlib import ExitStack
from pathlib import Path

from app.employee_gui.rfid_input import HIDBuffer, WIN32_SHORTCUT_MASK, OTHER_SHORTCUT_MASK
from app.services.rfid_card_policy import uid_value
from app.models.rfid_card import RfidCardValidationError
from scripts.windows_autostart import ROOT, instance_lock


class RegistrationLock:
    """Retain the attendance launcher's OS locks until the registration UI closes."""
    def __init__(self, db_path, config_path=None):
        db = Path(db_path).expanduser().resolve()
        # Source launcher uses ROOT; packaged supervisor uses config directory.
        roots = {ROOT.resolve()}
        if config_path is not None:
            roots.add(Path(config_path).resolve().parent)
        self.paths = tuple(root / ".runtime" / "attendance.lock"
                           for root in sorted(roots, key=str)) + (
            db.with_name(db.name + ".rfid-launcher.lock"),)
        self._stack = None

    def acquire(self):
        if self._stack is not None:
            raise RuntimeError("Registration lock already held")
        with ExitStack() as stack:
            for path in self.paths:
                stack.enter_context(instance_lock(path))
            self._stack = stack.pop_all()

    def close(self):
        stack, self._stack = self._stack, None
        if stack is not None:
            stack.close()


class RegistrationCapture:
    """Handle a complete HID frame only when the dedicated UID widget has focus."""
    MODIFIERS = frozenset(("Shift_L","Shift_R","Control_L","Control_R","Alt_L","Alt_R",
                           "Meta_L","Meta_R","Super_L","Super_R","Caps_Lock","Num_Lock"))

    def __init__(self, *, windowing_system, on_uid, on_status, buffer=None):
        self.buffer = HIDBuffer() if buffer is None else buffer
        self.mask = WIN32_SHORTCUT_MASK if windowing_system == "win32" else OTHER_SHORTCUT_MASK
        self.on_uid, self.on_status = on_uid, on_status
        self.closed = False

    def key(self, event):
        if self.closed:
            return "break"
        key, char = event.keysym, event.char
        if key in self.MODIFIERS:
            return None
        if int(event.state) & self.mask:
            self.buffer.invalidate()
            return "break"
        if key in ("Return","KP_Enter") or char in ("\r","\n"):
            frame = self.buffer.enter(1)
            self.on_uid("")
            if frame is None or frame.error:
                self.on_status("UID 입력이 없거나 중단되었습니다. 다시 태그하세요.", False)
                return "break"
            try:
                uid = uid_value(frame.raw_uid)
            except RfidCardValidationError:
                self.on_status("유효하지 않은 UID입니다. 다시 태그하세요.", False)
                return "break"
            self.on_uid(uid)
            self.on_status("UID 수신 완료 · 관리 번호를 입력하고 저장하세요.", True)
            return "break"
        if not char and len(key) == 1 and key in "0123456789":
            char = key
        elif not char and key.startswith("KP_") and key[3:] in tuple("0123456789"):
            char = key[3:]
        if len(char) == 1 and char.isprintable():
            if not self.buffer.pending:
                self.on_uid("")
                self.on_status("RFID 수신 중 · Enter 대기", False)
            self.buffer.feed(char,1)
            return "break"
        if self.buffer.pending:
            self.buffer.invalidate()
        return None if key in ("Tab","ISO_Left_Tab","Escape") else "break"

    def focus_lost(self, _event=None):
        if not self.closed and self.buffer.pending:
            # Latch interruption until the terminator; never accept a suffix.
            self.buffer.invalidate()
            self.on_uid("")
            self.on_status("입력이 중단되었습니다. UID 읽기 버튼으로 다시 시작하세요.", False)

    def reset(self):
        if not self.closed:
            self.buffer.reset()
            self.on_uid("")
            self.on_status("UID 입력 대기 · RFID 카드를 태그하세요.", False)

    def close(self):
        self.closed = True
        self.buffer.reset()
