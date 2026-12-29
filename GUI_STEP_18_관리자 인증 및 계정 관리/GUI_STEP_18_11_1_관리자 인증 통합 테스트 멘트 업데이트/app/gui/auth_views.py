"""First-admin signup, username/password login, and authenticated password-change views."""
import tkinter as tk

from app.gui.theme import (BG, WHITE, NAV, NAV_MUTED, INK, MUTED, BORDER,
                           Theme, label, panel)

from app.gui.components import button, entry, checkbutton, set_invalid
from app.gui.styles import DANGER as ERROR
from app.models.auth import (AuthError, RegistrationInputError, DuplicateAdminUsername,
                             PasswordConfirmationError, PasswordPolicyError, InvalidPassword, LoginLocked)


def _password_entry(parent, theme):
    widget = entry(parent, theme, password=True, exportselection=False)
    # Keep paste/password managers usable; prevent ordinary copy/cut of a
    # temporarily revealed password. This is not an OS security boundary.
    for sequence in ("<<Copy>>", "<<Cut>>"):
        widget.bind(sequence, lambda event: "break")
    return widget


class RegistrationFrame(tk.Frame):
    """One-time signup form. Business validation and persistence stay in Service."""

    def __init__(self, root, on_submit):
        super().__init__(root, bg=BG)
        self.theme = Theme(root)
        self.on_submit = on_submit
        self.pack(fill="both", expand=True)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        brand = tk.Frame(self, bg=NAV)
        brand.grid(row=0, column=0, sticky="ns")
        brand.columnconfigure(0, minsize=max(250, self.theme.fonts["brand"].measure("RFID 근태 관리")+56))
        label(brand, self.theme, "RFID 근태 관리", font="brand", fg=WHITE, bg=NAV).grid(
            row=0, column=0, sticky="w", padx=28, pady=(40, 5))
        label(brand, self.theme, "최초 관리자 설정", fg=NAV_MUTED, bg=NAV).grid(
            row=1, column=0, sticky="w", padx=28)

        area = tk.Frame(self, bg=BG)
        area.grid(row=0, column=1, sticky="nsew", padx=28, pady=20)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        area.rowconfigure(2, weight=1)
        card = panel(area)
        card.grid(row=1, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)
        label(card, self.theme, "최초 관리자 회원가입", font="title", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=24, pady=(18, 5))
        note = label(card, self.theme, "최초 계정 등록 후 공개 회원가입은 종료됩니다.",
                     fg=MUTED, bg=WHITE, wraplength=380)
        note.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 12))

        self.entries = {}
        fields = (
            ("username", "아이디", False),
            ("display_name", "이름", False),
            ("password", "비밀번호", True),
            ("confirmation", "비밀번호 확인", True),
        )
        for index, (key, caption, secret) in enumerate(fields):
            row = 2 + 2 * index
            label(card, self.theme, caption, font="section", bg=WHITE).grid(
                row=row, column=0, sticky="w", padx=24, pady=(0, 4))
            field = entry(card, self.theme, password=secret, exportselection=False, width=30)
            field.grid(row=row + 1, column=0, sticky="ew", padx=24, pady=(0, 10))
            field.bind("<Return>", self._enter)
            field.bind("<KP_Enter>", self._enter)
            self.entries[key] = field

        self.policy_note = label(card, self.theme,
            "아이디: 영문·숫자로 시작하는 3~32자 (._- 허용)\n"
            "비밀번호: 15~128자, 비밀번호 확인과 동일하게 입력",
            font="small", fg=MUTED, bg=WHITE, wraplength=380)
        self.policy_note.grid(row=10, column=0, sticky="ew", padx=24, pady=(0, 6))
        self.status = label(card, self.theme, "", fg=ERROR, bg=WHITE, wraplength=380)
        self.status.grid(row=11, column=0, sticky="ew", padx=24, pady=(0, 8))
        self.submit_button = button(card, "관리자 계정 생성", self.submit)
        self.submit_button.grid(row=12, column=0, sticky="ew", padx=24, pady=(0, 18))
        self.entries["username"].focus_set()

    def _enter(self, event):
        self.submit()
        return "break"

    def _clear_secrets(self):
        for key in ("password", "confirmation"):
            field = self.entries[key]
            if field.winfo_exists():
                field.delete(0, "end")

    def destroy(self):
        self._clear_secrets()
        super().destroy()

    def submit(self):
        if self.submit_button.instate(["disabled"]):
            return
        for field in self.entries.values():
            set_invalid(field, False)
        self.submit_button.state(["disabled"])
        try:
            username, name, password, confirmation = (
                self.entries[key].get() for key in ("username", "display_name", "password", "confirmation"))
            # Clear visible secrets before any persistence call, even on validation failure.
            self._clear_secrets()
            error = self.on_submit(username, name, password, confirmation)
        except Exception:
            # Unexpected UI/registration errors are not a success or a safe
            # retry. Never render raw exception details containing form data.
            error = None
        finally:
            password = confirmation = None
        if not self.winfo_exists():
            return
        # Success/closed registration destroys this form through the Controller.
        # Any error that remains on the form permits correction and retry.
        if not isinstance(error, AuthError):
            self.status.configure(text="등록 결과를 확인할 수 없습니다. 프로그램을 다시 실행하세요.")
            return
        self.status.configure(text=str(error))
        self.update_idletasks()
        root = self.winfo_toplevel()
        width, height = root.minsize()
        root.minsize(max(width, self.winfo_reqwidth()), max(height, self.winfo_reqheight()))
        self.submit_button.state(["!disabled"])
        if isinstance(error, RegistrationInputError):
            key = error.field
        elif isinstance(error, DuplicateAdminUsername):
            key = "username"
        elif isinstance(error, PasswordConfirmationError):
            key = "confirmation"
        elif isinstance(error, PasswordPolicyError):
            key = "password"
        else:
            key = "password"
        field = self.entries.get(key, self.entries["username"])
        set_invalid(field)
        field.focus_set()


class LoginFrame(tk.Frame):
    """Explicit ID/password form with temporary reveal; no credential persistence."""

    def __init__(self, root, on_submit, *, ready=True, message=""):
        super().__init__(root, bg=BG)
        self.theme = Theme(root)
        self.on_submit = on_submit
        self.ready = ready
        self._lock_job = None
        self._lock_reader = None
        self._lock_notice = ""
        self.pack(fill="both", expand=True)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        brand = tk.Frame(self, bg=NAV, width=280)
        brand.grid(row=0, column=0, sticky="ns")
        brand.columnconfigure(0, minsize=max(260, self.theme.fonts["title"].measure("RFID 근태 관리")+55))
        label(brand, self.theme, "RFID 근태 관리", font="brand", fg=WHITE, bg=NAV).grid(
            row=0, column=0, sticky="w", padx=30, pady=(40, 5))
        label(brand, self.theme, "관리자 전용", fg=NAV_MUTED, bg=NAV).grid(
            row=1, column=0, sticky="w", padx=30)

        area = tk.Frame(self, bg=BG)
        area.grid(row=0, column=1, sticky="nsew", padx=36, pady=24)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        area.rowconfigure(2, weight=1)
        card = panel(area)
        card.grid(row=1, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)
        label(card, self.theme, "관리자 로그인", font="title", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=24, pady=(22, 8))
        label(card, self.theme, "등록한 아이디와 비밀번호를 입력하세요.", fg=MUTED, bg=WHITE,
              wraplength=350).grid(row=1, column=0, sticky="w", padx=24, pady=(0, 16))
        label(card, self.theme, "아이디", font="section", bg=WHITE).grid(
            row=2, column=0, sticky="w", padx=24, pady=(0, 6))
        self.username_entry = entry(card, self.theme, exportselection=False, width=30)
        self.username_entry.grid(row=3, column=0, sticky="ew", padx=24, pady=(0, 13))
        label(card, self.theme, "비밀번호", font="section", bg=WHITE).grid(
            row=4, column=0, sticky="w", padx=24, pady=(0, 6))
        self.password_entry = entry(card, self.theme, password=True, exportselection=False, width=30)
        self.entry = self.password_entry  # Legacy widget reference; not a login fallback.
        self.password_entry.grid(row=5, column=0, sticky="ew", padx=24)
        self._mask = self.password_entry.cget("show")
        self.show_password = tk.BooleanVar(master=self, value=False)
        self.reveal_button = checkbutton(card, "비밀번호 표시", variable=self.show_password,
                                         command=self._toggle_password)
        self.reveal_button.grid(row=6, column=0, sticky="w", padx=24, pady=(8, 0))
        for field in (self.username_entry, self.password_entry):
            field.bind("<Return>", self._enter)
            field.bind("<KP_Enter>", self._enter)
        # Masking isn't memory protection. Prevent normal copy/cut actions
        # from exporting a temporarily revealed password; paste remains usable.
        for sequence in ("<<Copy>>", "<<Cut>>"):
            self.password_entry.bind(sequence, lambda event: "break")

        self.status = label(card, self.theme, message, fg=MUTED if ready else ERROR,
                            bg=WHITE, wraplength=350)
        self.status.grid(row=7, column=0, sticky="ew", padx=24, pady=(9, 12))
        self.button = button(card, "관리자 로그인", self.submit)
        self.button.grid(row=8, column=0, sticky="ew", padx=24, pady=(0, 22))
        if ready:
            self.username_entry.focus_set()
        else:
            for widget in (self.username_entry, self.password_entry, self.reveal_button, self.button):
                widget.state(["disabled"])

    def _toggle_password(self):
        visible = self.ready and not self.button.instate(["disabled"]) and self.show_password.get()
        self.password_entry.configure(show="" if visible else self._mask)
        if not visible:
            self.show_password.set(False)

    def _mask_password(self):
        self.show_password.set(False)
        self.password_entry.configure(show=self._mask)

    def _clear_password(self):
        self._mask_password()
        self.password_entry.delete(0, "end")

    def _cancel_login_lock(self):
        job, self._lock_job = self._lock_job, None
        self._lock_reader = None
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass

    def _set_login_controls(self, enabled):
        for widget in (self.username_entry, self.password_entry, self.reveal_button, self.button):
            widget.state(["!disabled" if enabled else "disabled"])

    def _lock_message(self, message):
        return message + ("\n" + self._lock_notice if self._lock_notice else "")

    def start_login_lock(self, seconds, remaining, *, notice=""):
        """Suspend only the login form and refresh against the real DB lock."""
        self._cancel_login_lock()
        self._lock_reader = remaining
        self._lock_notice = notice
        self.ready = False
        self._clear_password()
        self._set_login_controls(False)
        self._show_error(self._lock_message(str(LoginLocked(seconds))))
        self._lock_job = self.after(1000, self._refresh_login_lock)

    def _refresh_login_lock(self):
        self._lock_job = None
        reader = self._lock_reader
        if reader is None or not self._is_alive():
            return
        try:
            seconds = reader()
            if type(seconds) is not int or seconds < 0:
                raise ValueError("Invalid lock state")
        except Exception:
            # Cannot confirm unlock. Fail closed; no DB mutation or retry login.
            self._lock_reader = None
            self.status.configure(
                text=self._lock_message("로그인 제한 상태를 확인할 수 없습니다. 프로그램을 다시 실행하세요."),
                fg=ERROR)
            return
        if seconds > 0:
            self.status.configure(text=self._lock_message(str(LoginLocked(seconds))), fg=ERROR)
            self._lock_job = self.after(1000, self._refresh_login_lock)
            return
        self._lock_reader = None
        self.ready = True
        self._set_login_controls(True)
        self.status.configure(text=self._lock_message("로그인 제한이 해제되었습니다. 다시 로그인하세요."), fg=MUTED)
        self.password_entry.focus_set()

    def destroy(self):
        self._cancel_login_lock()
        # Wipe the widget value before destruction, not a guarantee of memory zeroization.
        if self.password_entry.winfo_exists():
            self._clear_password()
        super().destroy()

    def _is_alive(self):
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _enter(self, event):
        self.submit()
        return "break"

    def _show_error(self, message):
        self.status.configure(text=message, fg=ERROR)
        self.update_idletasks()
        root = self.winfo_toplevel()
        width, height = root.minsize()
        root.minsize(max(width, self.winfo_reqwidth()), max(height, self.winfo_reqheight()))

    def submit(self):
        if not self.ready or self.button.instate(["disabled"]):
            return
        for field in (self.username_entry, self.password_entry):
            set_invalid(field, False)
        username = self.username_entry.get()
        password = self.password_entry.get()
        self.button.state(["disabled"])
        self.reveal_button.state(["disabled"])
        self._clear_password()  # Immediately re-mask and remove the visible secret.
        try:
            if not username.strip() or not password:
                field = self.username_entry if not username.strip() else self.password_entry
                self._show_error("아이디와 비밀번호를 모두 입력하세요.")
                set_invalid(field)
                field.focus_set()
                return
            try:
                error = self.on_submit(username, password)
            except Exception:
                error = "인증 처리 결과를 확인할 수 없습니다. 프로그램을 다시 실행하세요."
            if not self._is_alive() or not self.ready:
                return  # Successful login destroys the form; lock owns the controls/message.
            # A successful callback must remove the form; an unexpected result
            # must not be interpreted as an authenticated UI.
            if not isinstance(error, str) or not error:
                error = "인증 처리 결과를 확인할 수 없습니다. 프로그램을 다시 실행하세요."
            self._show_error(error)
            set_invalid(self.username_entry)
            set_invalid(self.password_entry)
            self.password_entry.focus_set()
        finally:
            password = None
            if self._is_alive() and self.ready:
                self.button.state(["!disabled"])
                self.reveal_button.state(["!disabled"])


class PasswordChangeDialog(tk.Toplevel):
    """Authenticated self-service change; the service owns all validation."""

    def __init__(self, root, theme, on_submit):
        super().__init__(root)
        self.title("관리자 비밀번호 변경")
        self.transient(root)
        self.configure(bg=BG)
        self.theme = theme
        self.on_submit = on_submit
        self.resizable(True, True)
        self.columnconfigure(0, weight=1)
        body = panel(self)
        body.grid(row=0, column=0, sticky="ew", padx=22, pady=22)
        body.columnconfigure(0, weight=1)
        label(body, self.theme, "비밀번호 변경", font="title", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=23, pady=(22, 6))
        note = label(body, self.theme,
                     "새 비밀번호는 15~128자이며 현재 비밀번호와 달라야 합니다. 변경 후 다시 로그인합니다.",
                     fg=MUTED, bg=WHITE, wraplength=360)
        note.grid(row=1, column=0, sticky="ew", padx=23, pady=(0, 20))
        self.entries = []
        self._masks = []
        for index, text in enumerate(("현재 비밀번호", "새 비밀번호", "새 비밀번호 확인")):
            label(body, self.theme, text, font="section", bg=WHITE).grid(
                row=2+2*index, column=0, sticky="w", padx=23, pady=(0, 5))
            field = _password_entry(body, self.theme)
            field.grid(row=3+2*index, column=0, sticky="ew", padx=23, pady=(0, 15))
            field.bind("<Return>", self._enter)
            field.bind("<KP_Enter>", self._enter)
            self.entries.append(field)
            self._masks.append(field.cget("show"))
        self.show_password = tk.BooleanVar(master=self, value=False)
        self.reveal_button = checkbutton(body, "비밀번호 표시", variable=self.show_password,
                                         command=self._toggle_password)
        self.reveal_button.grid(row=8, column=0, sticky="w", padx=23, pady=(0, 8))
        self.status = label(body, self.theme, "", fg=ERROR, bg=WHITE, wraplength=360)
        self.status.grid(row=9, column=0, sticky="ew", padx=23, pady=(0, 8))
        actions = tk.Frame(body, bg=WHITE)
        actions.grid(row=10, column=0, sticky="e", padx=23, pady=(0, 22))
        self.cancel_button = button(actions, "취소", self.destroy, variant="secondary")
        self.cancel_button.pack(side="left", padx=(0, 8))
        self.save_button = button(actions, "변경", self.submit)
        self.save_button.pack(side="left")
        self.bind("<Escape>", lambda event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        self.minsize(max(460, self.winfo_reqwidth()), self.winfo_reqheight())
        self.grab_set()
        self.entries[0].focus_set()

    def _is_alive(self):
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _enter(self, event):
        self.submit()
        return "break"

    def _toggle_password(self):
        visible = not self.save_button.instate(["disabled"]) and self.show_password.get()
        for field, mask in zip(self.entries, self._masks):
            field.configure(show="" if visible else mask)
        if not visible:
            self.show_password.set(False)

    def _clear_secrets(self):
        # May also run during partial construction / Tk teardown.
        for field, mask in zip(getattr(self, "entries", ()), getattr(self, "_masks", ())):
            if field.winfo_exists():
                field.configure(show=mask)
                field.delete(0, "end")
        if hasattr(self, "show_password"):
            self.show_password.set(False)

    def destroy(self):
        # Clear widget values on submit, cancel, close or session revocation.
        # Python/Tk memory zeroization is not guaranteed.
        try:
            self._clear_secrets()
        except tk.TclError:
            pass
        super().destroy()

    def _show_error(self, error):
        self.status.configure(text=str(error))
        if isinstance(error, PasswordConfirmationError):
            indices = (2,)
        elif isinstance(error, PasswordPolicyError):
            indices = (1,)
        elif isinstance(error, InvalidPassword):
            indices = (0,)
        else:
            indices = ()
        for index in indices:
            set_invalid(self.entries[index])
        self.entries[indices[0] if indices else 0].focus_set()
        self.update_idletasks()
        width, height = self.minsize()
        self.minsize(max(width, self.winfo_reqwidth()), max(height, self.winfo_reqheight()))

    def submit(self):
        if self.save_button.instate(["disabled"]):
            return
        for field in self.entries:
            set_invalid(field, False)
        current, new, confirmation = [field.get() for field in self.entries]
        self.save_button.state(["disabled"])
        self.reveal_button.state(["disabled"])
        self._clear_secrets()
        try:
            if not current:
                error = InvalidPassword("현재 비밀번호를 입력하세요.")
            else:
                # Pass confirmation separately; validation belongs to Service.
                error = self.on_submit(current, new, confirmation)
        except Exception:
            # A callback should hand control back to LoginFrame on a DB
            # failure. If its outcome is unclear, never display success/retry.
            error = None
        finally:
            current = new = confirmation = None
        if not self._is_alive():
            return  # Successful change or revoked session closed the dialog.
        if not isinstance(error, AuthError):
            self.status.configure(text="변경 결과를 확인할 수 없습니다. 창을 닫고 다시 로그인하세요.")
            return
        self._show_error(error)
        self.save_button.state(["!disabled"])
        self.reveal_button.state(["!disabled"])
