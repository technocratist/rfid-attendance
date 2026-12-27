"""Shared local-modal Tk dialogs; no DB, services, auth, or mutation callbacks."""
import tkinter as tk
from tkinter import ttk

from app.gui.components.widgets import button, entry, label, panel, set_invalid
from app.gui.dialog_policy import DialogKind, MESSAGE_SPECS, InputRules, validate_input
from app.gui.styles import BG, WHITE, INK, MUTED, BLUE, DANGER, SPACE_SM, SPACE_MD, SPACE_LG, SPACE_XL


def _exists(widget):
    if widget is None:
        return False
    try:
        return bool(widget.winfo_exists())
    except tk.TclError:
        return False


def _invoke_on_enter(widget):
    """Explicit keyboard binding avoids invoking a button twice via ttk class bindings."""
    def invoke(event):
        widget.invoke()
        return "break"
    widget.bind("<Return>", invoke)
    widget.bind("<KP_Enter>", invoke)


class ModalDialog(tk.Toplevel):
    """Single-use synchronous local modal. Destroying the window means cancellation.

    Use from Tk's UI thread with a visible parent; callers must not hold database
    transactions open while waiting for user input.
    """
    def __init__(self, parent, theme, *, title, cancel_result=None):
        super().__init__(parent)
        self.withdraw()
        self.owner = parent.winfo_toplevel()
        self.theme = theme
        self.result = cancel_result
        self._finished = False
        self._shown = False
        self._default_focus = None
        self.title(title)
        self.transient(self.owner)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", self._escape)
        self.columnconfigure(0, weight=1)
        self.body = panel(self)
        self.body.grid(row=0, column=0, sticky="nsew", padx=SPACE_MD, pady=SPACE_MD)
        self.body.columnconfigure(0, weight=1)
        self.wrap = max(180, min(440, self.winfo_screenwidth() - 104))

    def _escape(self, event=None):
        self.cancel()
        return "break"

    def cancel(self):
        # result starts in the cancelled state and is never changed by dismissal.
        if not self._finished:
            self._finished = True
            if _exists(self):
                self.destroy()

    def _finish(self, result):
        if self._finished or not _exists(self):
            return
        self._finished = True
        self.result = result
        self.destroy()

    def _position(self):
        self.update_idletasks()
        width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        x = self.owner.winfo_rootx() + (self.owner.winfo_width() - width) // 2
        y = self.owner.winfo_rooty() + (self.owner.winfo_height() - height) // 2
        # Clamp normal desktop placement to the primary screen. Multi-monitor
        # native work-area coordinates are not available via this simple policy.
        x = max(0, min(x, screen_w - width))
        y = max(0, min(y, screen_h - height - 60))
        self.geometry(f"+{x}+{y}")

    def show(self):
        if self._shown:
            raise RuntimeError("A dialog can only be shown once")
        self._shown = True
        if not _exists(self):
            return self.result
        previous_focus = previous_grab = None
        try:
            if not _exists(self.owner) or not self.owner.winfo_viewable():
                return self.result
            previous_focus = self.owner.focus_get()
            previous_grab = self.owner.grab_current()
            if previous_grab is not None and previous_grab.grab_status() == "global":
                # Never replace an existing global grab.
                return self.result
            self._position()
            self.deiconify()
            if not self.winfo_viewable():
                self.wait_visibility()
            if not _exists(self):
                return self.result
            self.grab_set()
            (self._default_focus or self).focus_set()
            self.wait_window(self)
        except tk.TclError:
            # Parent/application teardown during a modal wait is cancellation.
            # A live dialog with a genuine Tk failure is not silently accepted.
            if _exists(self):
                raise
        finally:
            if _exists(self):
                self.destroy()
            if _exists(self.owner):
                try:
                    # A child of a local modal restores its prior local grab.
                    if (_exists(previous_grab) and previous_grab.winfo_viewable()
                            and self.owner.grab_current() is None):
                        previous_grab.grab_set()
                    if _exists(previous_focus) and previous_focus.winfo_viewable():
                        previous_focus.focus_set()
                except tk.TclError:
                    pass
        return self.result

    def _heading(self, text, accent):
        label(self.body, self.theme, text, font="card", fg=accent, bg=WHITE,
              wraplength=self.wrap).grid(row=0, column=0, sticky="ew",
                                         padx=SPACE_XL, pady=(SPACE_XL, SPACE_SM))

    def _message(self, text, row=1):
        if len(text) <= 180 and text.count("\n") <= 3:
            widget = label(self.body, self.theme, text, bg=WHITE, wraplength=self.wrap)
            widget.grid(row=row, column=0, sticky="ew", padx=SPACE_XL, pady=(0, SPACE_LG))
            return
        # Keep long diagnostic messages readable/scrollable, not oversized dialogs.
        frame = tk.Frame(self.body, bg=WHITE)
        frame.grid(row=row, column=0, sticky="ew", padx=SPACE_XL, pady=(0, SPACE_LG))
        frame.columnconfigure(0, weight=1)
        font = self.theme.fonts["body"]
        char_width = max(1, font.measure("0"))
        size = max(20, self.wrap // char_width)
        text_box = tk.Text(frame, width=size, height=6, font=font, wrap="word",
                           bg=WHITE, fg=INK, relief="flat", bd=0, highlightthickness=0,
                           takefocus=True)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=text_box.yview,
                               style="Admin.Vertical.TScrollbar")
        text_box.configure(yscrollcommand=scroll.set)
        text_box.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        text_box.insert("1.0", text)
        text_box.configure(state="disabled")
        self.message_text = text_box


class MessageDialog(ModalDialog):
    def __init__(self, parent, theme, kind: DialogKind, message: str, *, title=None):
        spec = MESSAGE_SPECS[kind]
        heading = spec.title if title is None else title
        if not isinstance(heading, str) or not isinstance(message, str):
            raise TypeError("title and message must be text")
        super().__init__(parent, theme, title=heading,
                         cancel_result=False if spec.confirmation else None)
        self.kind = kind
        self.spec = spec
        self._heading(heading, spec.accent)
        self._message(message)
        actions = tk.Frame(self.body, bg=WHITE)
        actions.grid(row=2, column=0, sticky="e", padx=SPACE_XL, pady=(0, SPACE_XL))
        self.cancel_button = None
        if spec.confirmation:
            self.cancel_button = button(actions, "취소", self.cancel, variant="secondary")
            self.cancel_button.pack(side="left", padx=(0, SPACE_SM))
            _invoke_on_enter(self.cancel_button)
        self.accept_button = button(actions, spec.action, self._accept, variant=spec.variant)
        self.accept_button.pack(side="left")
        _invoke_on_enter(self.accept_button)
        self._default_focus = self.cancel_button if spec.default_focus == "cancel" else self.accept_button

    def _accept(self):
        # Confirmation is explicit; informational acknowledgement has no result.
        self._finish(True if self.spec.confirmation else None)


class TextInputDialog(ModalDialog):
    def __init__(self, parent, theme, prompt: str, *, title="입력", initial="",
                 rules=None):
        rules = InputRules() if rules is None else rules
        if not isinstance(rules, InputRules):
            raise TypeError("rules must be InputRules")
        if not isinstance(title, str) or not isinstance(prompt, str):
            raise TypeError("title and prompt must be text")
        if not isinstance(initial, str) or "\n" in initial or "\r" in initial:
            raise ValueError("initial must be single-line text")
        super().__init__(parent, theme, title=title, cancel_result=None)
        self.rules = rules
        self._heading(title, BLUE)
        self._message(prompt)
        self.value = tk.StringVar(master=self, value=initial)
        self.input = entry(self.body, theme, textvariable=self.value, width=30)
        self.input.grid(row=2, column=0, sticky="ew", padx=SPACE_XL)
        self.error = label(self.body, theme, "", font="small", fg=DANGER, bg=WHITE,
                           wraplength=self.wrap)
        self.error.grid(row=3, column=0, sticky="ew", padx=SPACE_XL, pady=(SPACE_SM, SPACE_MD))
        actions = tk.Frame(self.body, bg=WHITE)
        actions.grid(row=4, column=0, sticky="e", padx=SPACE_XL, pady=(0, SPACE_XL))
        self.cancel_button = button(actions, "취소", self.cancel, variant="secondary")
        self.cancel_button.pack(side="left", padx=(0, SPACE_SM))
        self.accept_button = button(actions, "확인", self.submit)
        self.accept_button.pack(side="left")
        _invoke_on_enter(self.cancel_button)
        _invoke_on_enter(self.accept_button)
        self.input.bind("<Return>", self._submit_event)
        self.input.bind("<KP_Enter>", self._submit_event)
        self._default_focus = self.input
        self.input.selection_range(0, "end")

    def _submit_event(self, event=None):
        self.submit()
        return "break"

    def submit(self):
        if self._finished:
            return
        validation = validate_input(self.value.get(), self.rules)
        if not validation.valid:
            set_invalid(self.input)
            self.error.configure(text=validation.error)
            self.input.focus_set()
            return
        set_invalid(self.input, False)
        self._finish(validation.value)


def confirm_save(parent, theme, message="변경 사항을 저장하시겠습니까?", *, title=None) -> bool:
    return MessageDialog(parent, theme, DialogKind.SAVE, message, title=title).show() is True


def confirm_delete(parent, theme, message="선택한 항목을 삭제하시겠습니까?", *, title=None) -> bool:
    return MessageDialog(parent, theme, DialogKind.DELETE, message, title=title).show() is True


def show_info(parent, theme, message, *, title=None) -> None:
    MessageDialog(parent, theme, DialogKind.INFO, message, title=title).show()


def show_success(parent, theme, message, *, title=None) -> None:
    MessageDialog(parent, theme, DialogKind.SUCCESS, message, title=title).show()


def show_warning(parent, theme, message, *, title=None) -> None:
    MessageDialog(parent, theme, DialogKind.WARNING, message, title=title).show()


def show_error(parent, theme, message, *, title=None) -> None:
    MessageDialog(parent, theme, DialogKind.ERROR, message, title=title).show()


def ask_text(parent, theme, prompt, *, title="입력", initial="", required=True,
             max_length=200, strip=True, validator=None) -> str | None:
    rules = InputRules(required=required, max_length=max_length, strip=strip, validator=validator)
    return TextInputDialog(parent, theme, prompt, title=title, initial=initial, rules=rules).show()
