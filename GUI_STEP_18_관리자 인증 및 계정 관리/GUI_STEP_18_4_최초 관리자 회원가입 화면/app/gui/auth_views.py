"""First-admin signup, legacy login, and authenticated password-change views."""
import tkinter as tk

from app.gui.theme import (BG, WHITE, NAV, NAV_MUTED, INK, MUTED, BORDER,
                           Theme, label, panel)

from app.gui.components import button, entry, set_invalid
from app.gui.styles import DANGER as ERROR
from app.models.auth import (AuthError, RegistrationInputError, DuplicateAdminUsername,
                             PasswordConfirmationError, PasswordPolicyError)


def _password_entry(parent, theme):
    return entry(parent, theme, password=True)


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
        self.transition_note = label(card, self.theme,
            "STEP 18.4 테스트: admin 이외의 아이디는 STEP 18.5부터 로그인할 수 있습니다.",
            font="small", fg=MUTED, bg=WHITE, wraplength=380)
        self.transition_note.grid(row=11, column=0, sticky="ew", padx=24, pady=(0, 8))
        self.status = label(card, self.theme, "", fg=ERROR, bg=WHITE, wraplength=380)
        self.status.grid(row=12, column=0, sticky="ew", padx=24, pady=(0, 8))
        self.submit_button = button(card, "관리자 계정 생성", self.submit)
        self.submit_button.grid(row=13, column=0, sticky="ew", padx=24, pady=(0, 18))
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
    def __init__(self, root, on_submit, *, ready=True, message=""):
        super().__init__(root, bg=BG)
        self.theme = Theme(root)
        self.on_submit = on_submit
        self.ready = ready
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
        area.grid(row=0, column=1, sticky="nsew", padx=36, pady=32)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        area.rowconfigure(2, weight=1)
        card = panel(area)
        card.grid(row=1, column=0, sticky="ew")
        card.columnconfigure(0, weight=1)
        label(card, self.theme, "관리자 로그인", font="title", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=24, pady=(25, 8))
        label(card, self.theme, "관리자 비밀번호를 입력하세요.", fg=MUTED, bg=WHITE).grid(
            row=1, column=0, sticky="w", padx=24, pady=(0, 23))
        label(card, self.theme, "비밀번호", font="section", bg=WHITE).grid(
            row=2, column=0, sticky="w", padx=24, pady=(0, 6))
        self.entry = _password_entry(card, self.theme)
        self.entry.grid(row=3, column=0, sticky="ew", padx=24)
        self.entry.bind("<Return>", self._enter)
        self.status = label(card, self.theme, message, fg=MUTED if ready else ERROR,
                            bg=WHITE, wraplength=320)
        self.status.grid(row=4, column=0, sticky="ew", padx=24, pady=(10, 12))
        self.status.bind("<Configure>", lambda event: self.status.configure(wraplength=max(1, event.width-2)))
        self.button = button(card, "관리자 모드 입장", self.submit)
        self.button.grid(row=5, column=0, sticky="ew", padx=24, pady=(0, 25))
        if ready:
            self.entry.focus_set()
        else:
            self.entry.state(["disabled"])
            self.button.state(["disabled"])

    def _enter(self, event):
        self.submit()
        return "break"

    def submit(self):
        if not self.ready or self.button.instate(["disabled"]):
            return
        password = self.entry.get()
        self.entry.delete(0, "end")
        self.button.state(["disabled"])
        try:
            error = self.on_submit(password)
        finally:
            password = None
        if error is not None and self.winfo_exists():
            self.status.configure(text=error, fg=ERROR)
            self.button.state(["!disabled"])
            self.entry.focus_set()


class PasswordChangeDialog(tk.Toplevel):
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
        note = label(body, self.theme, "새 비밀번호는 15~128자로 설정하세요. 변경 후 다시 로그인합니다.",
                     fg=MUTED, bg=WHITE, wraplength=360)
        note.grid(row=1, column=0, sticky="ew", padx=23, pady=(0, 20))
        self.entries = []
        for index, text in enumerate(("현재 비밀번호", "새 비밀번호", "새 비밀번호 확인")):
            label(body, self.theme, text, font="section", bg=WHITE).grid(
                row=2+2*index, column=0, sticky="w", padx=23, pady=(0, 5))
            entry = _password_entry(body, self.theme)
            entry.grid(row=3+2*index, column=0, sticky="ew", padx=23, pady=(0, 15))
            self.entries.append(entry)
        self.status = label(body, self.theme, "", fg=ERROR, bg=WHITE, wraplength=360)
        self.status.grid(row=8, column=0, sticky="ew", padx=23, pady=(0, 8))
        actions = tk.Frame(body, bg=WHITE)
        actions.grid(row=9, column=0, sticky="e", padx=23, pady=(0, 22))
        button(actions, "취소", self.destroy, variant="secondary").pack(
            side="left", padx=(0, 8))
        self.save_button = button(actions, "변경", self.submit)
        self.save_button.pack(side="left")
        self.bind("<Escape>", lambda event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        self.minsize(max(460, self.winfo_reqwidth()), self.winfo_reqheight())
        self.grab_set()
        self.entries[0].focus_set()

    def submit(self):
        if self.save_button.instate(["disabled"]):
            return
        current, new, confirm = [entry.get() for entry in self.entries]
        for entry in self.entries:
            entry.delete(0, "end")
        if new != confirm:
            self.status.configure(text="새 비밀번호 확인이 일치하지 않습니다.")
            self.entries[0].focus_set()
            return
        self.save_button.state(["disabled"])
        try:
            error = self.on_submit(current, new)
        finally:
            current = new = confirm = None
        if error is not None and self.winfo_exists():
            self.status.configure(text=error)
            self.save_button.state(["!disabled"])
            self.entries[0].focus_set()
