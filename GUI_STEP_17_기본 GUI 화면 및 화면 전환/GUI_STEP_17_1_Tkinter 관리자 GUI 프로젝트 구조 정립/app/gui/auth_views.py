"""Password-only owner login and authenticated password-change view."""
import tkinter as tk
from tkinter import ttk

from app.gui.theme import (BG, WHITE, NAV, NAV_MUTED, INK, MUTED, BORDER,
                           Theme, label, panel)

ERROR = "#A92124"


def _password_entry(parent, theme):
    return ttk.Entry(parent, show="•", font=theme.fonts["body"],
                     style="Admin.Password.TEntry", takefocus=True)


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
        self.button = ttk.Button(card, text="관리자 모드 입장", style="Admin.Primary.TButton",
                                 command=self.submit)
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
        ttk.Button(actions, text="취소", style="Admin.Secondary.TButton", command=self.destroy).pack(
            side="left", padx=(0, 8))
        self.save_button = ttk.Button(actions, text="변경", style="Admin.Primary.TButton", command=self.submit)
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
