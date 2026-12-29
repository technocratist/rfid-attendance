"""Authenticated administrator account list and registration/state form.

This view has no database access. Every operation is routed through the
controller to the session-bound Service, including refresh.
"""
from datetime import datetime, timedelta, timezone
import tkinter as tk

from app.gui.components.widgets import button, entry, label, panel, set_invalid
from app.gui.components.table import DataTable, TableColumn
from app.gui.components.dialogs import confirm_save, confirm_delete
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS
from app.models.auth import (
    AdminAccount, AuthError, DuplicateAdminUsername, RegistrationInputError,
    PasswordConfirmationError, PasswordPolicyError, SUPER_ADMIN, ADMIN,
)

_KST = timezone(timedelta(hours=9))
_COLUMNS = (
    TableColumn("username", "아이디", 155, 100),
    TableColumn("name", "이름", 155, 100),
    TableColumn("state", "상태", 95, 75, "center"),
    TableColumn("created", "등록 시각 (KST)", 170, 135),
    TableColumn("updated", "변경 시각 (KST)", 170, 135),
    TableColumn("role", "권한", 105, 85, "center"),
)


def _time_text(value):
    try:
        return datetime.fromtimestamp(value, _KST).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, TypeError, OSError):
        return "—"


def account_rows(accounts, own_id):
    """Use stable internal IDs for selection, not the display name or row index."""
    return [
        (account.admin_id,
         (account.username, account.display_name,
          ("활성" if account.is_active else "비활성") +
          (" · 본인" if account.admin_id == own_id else ""),
          _time_text(account.created_at), _time_text(account.updated_at),
          "최고 관리자" if account.role == SUPER_ADMIN else "일반 관리자"))
        for account in accounts
    ]


def state_actions(account, active_count):
    """A UI hint only; the service rechecks the actual DB under the write lock."""
    if account is None or account.role == SUPER_ADMIN or account.deleted_at is not None:
        return False, False
    return not account.is_active, account.is_active and active_count > 1


class AdminAccountsDialog(tk.Toplevel):
    def __init__(self, root, theme, session, *, on_list, on_register, on_set_active, on_delete=None):
        super().__init__(root)
        self.withdraw()
        self.title("관리자 계정 관리")
        self.transient(root)
        self.configure(bg=BG)
        self.theme = theme
        self.session = session
        self.on_list = on_list
        self.on_register = on_register
        self.on_set_active = on_set_active
        self.on_delete = on_delete
        self._accounts = {}
        self._ready = False
        self._busy = False
        self.fields = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        body = panel(self)
        body.grid(row=0, column=0, sticky="nsew", padx=16, pady=16)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        heading = tk.Frame(body, bg=WHITE)
        heading.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 4))
        heading.columnconfigure(0, weight=1)
        label(heading, theme, "관리자 계정 관리", font="title", bg=WHITE).grid(row=0, column=0, sticky="w")
        self.close_button = button(heading, "닫기", self.destroy, variant="secondary")
        self.close_button.grid(row=0, column=1, sticky="e")
        self.count_label = label(body, theme, "목록 조회 중", fg=MUTED, bg=WHITE)
        self.count_label.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 8))

        self.table = DataTable(body, _COLUMNS, height=5)
        self.table.grid(row=2, column=0, sticky="nsew", padx=18)
        self.table.tree.bind("<<TreeviewSelect>>", lambda event: self._update_controls())
        actions = tk.Frame(body, bg=WHITE)
        actions.grid(row=3, column=0, sticky="ew", padx=18, pady=(10, 12))
        self.refresh_button = button(actions, "새로고침", self.refresh, variant="secondary")
        self.refresh_button.pack(side="left")
        self.delete_button = None
        if on_delete is not None and session.role == SUPER_ADMIN:
            self.delete_button = button(actions, "계정 삭제", self._delete, variant="danger")
            self.delete_button.pack(side="right", padx=(8, 0))
        self.disable_button = button(actions, "비활성화", lambda: self._change_state(False), variant="danger")
        self.disable_button.pack(side="right", padx=(8, 0))
        self.enable_button = button(actions, "활성화", lambda: self._change_state(True), variant="secondary")
        self.enable_button.pack(side="right")
        self.selection_label = label(body, theme, "", fg=MUTED, bg=WHITE, wraplength=680)
        self.selection_label.grid(row=4, column=0, sticky="ew", padx=18, pady=(0, 8))

        form = panel(body)
        form.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 10))
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        label(form, theme, "추가 관리자 등록", font="section", bg=WHITE).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 5))
        for index, (key, caption, secret) in enumerate((
            ("username", "아이디", False), ("name", "이름", False),
            ("password", "비밀번호", True), ("confirmation", "비밀번호 확인", True),
        )):
            row, col = 1 + 2 * (index // 2), index % 2
            label(form, theme, caption, bg=WHITE).grid(row=row, column=col, sticky="w", padx=12)
            field = entry(form, theme, password=secret, exportselection=False)
            field.grid(row=row + 1, column=col, sticky="ew", padx=12, pady=(3, 8))
            field.bind("<Return>", self._enter)
            field.bind("<KP_Enter>", self._enter)
            if secret:
                for sequence in ("<<Copy>>", "<<Cut>>"):
                    field.bind(sequence, lambda event: "break")
            self.fields[key] = field
        label(form, theme, "아이디 3~32자 · 비밀번호 15~128자", fg=MUTED, font="small", bg=WHITE).grid(
            row=5, column=0, sticky="w", padx=12, pady=(0, 10))
        self.register_button = button(form, "관리자 등록", self._submit_registration)
        self.register_button.grid(row=5, column=1, sticky="e", padx=12, pady=(0, 10))
        self.status = label(body, theme, "", bg=WHITE, wraplength=680)
        self.status.grid(row=6, column=0, sticky="ew", padx=18, pady=(0, 14))
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda event: self.destroy())
        self._update_controls()
        self.update_idletasks()
        self.minsize(max(700, self.winfo_reqwidth()), self.winfo_reqheight())
        self.deiconify()
        self.update_idletasks()
        self.grab_set()
        self.refresh_button.focus_set()

    def _alive(self):
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _enter(self, event):
        self._submit_registration()
        return "break"

    def _selected(self):
        ids = self.table.selected_ids()
        return self._accounts.get(ids[0]) if len(ids) == 1 else None

    def _update_controls(self):
        selected = self._selected()
        active_count = sum(a.is_active for a in self._accounts.values())
        activate, deactivate = state_actions(selected, active_count)
        for control, enabled in (
            (self.refresh_button, not self._busy),
            (self.register_button, self._ready and not self._busy),
            (self.enable_button, self._ready and not self._busy and activate),
            (self.disable_button, self._ready and not self._busy and deactivate),
        ):
            control.state(["!disabled" if enabled else "disabled"])
        if self.delete_button is not None:
            allowed = (self._ready and not self._busy and selected is not None
                       and selected.role == ADMIN and selected.deleted_at is None)
            self.delete_button.state(["!disabled" if allowed else "disabled"])
        if selected and selected.role == SUPER_ADMIN:
            text = "최고 관리자 계정은 비활성화하거나 삭제할 수 없습니다."
        elif selected and selected.is_active and active_count <= 1:
            text = "마지막 활성 관리자 계정은 비활성화할 수 없습니다."
        elif selected:
            text = f"선택된 관리자: {selected.username}" + (
                " (본인: 비활성화 시 로그아웃)" if selected.admin_id == self.session.admin_id else "")
        else:
            text = "상태를 변경할 계정을 선택하세요." if self._ready else ""
        self.selection_label.configure(text=text)

    def _status(self, text, *, error=False):
        self.status.configure(text=text, fg=DANGER if error else SUCCESS)

    def _clear_secrets(self):
        for key in ("password", "confirmation"):
            field = self.fields.get(key)
            if field is not None and field.winfo_exists():
                field.delete(0, "end")

    def _clear_all(self):
        for field in self.fields.values():
            field.delete(0, "end")
            set_invalid(field, False)

    def destroy(self):
        try:
            if hasattr(self, "fields"):
                self._clear_secrets()
        except tk.TclError:
            pass
        super().destroy()

    def _invoke(self, operation):
        try:
            return operation()
        except Exception:
            # No raw errors, credentials, or ambiguous success on the UI.
            return None

    def _uncertain(self):
        self._ready = False
        self._accounts = {}
        self.table.set_rows([])
        self.count_label.configure(text="관리자 목록 조회 불가")
        self._clear_secrets()
        self._status("처리 결과를 확인할 수 없습니다. 창을 닫고 다시 로그인하세요.", error=True)

    def refresh(self, message=""):
        if self._busy:
            return
        self._busy = True
        self._update_controls()
        result = self._invoke(self.on_list)
        if not self._alive():
            return
        self._busy = False
        if isinstance(result, tuple) and all(isinstance(a, AdminAccount) for a in result):
            self._accounts = {a.admin_id: a for a in result}
            self.table.set_rows(account_rows(result, self.session.admin_id))
            self._ready = True
            active = sum(a.is_active for a in result)
            self.count_label.configure(text=f"전체 {len(result)}명  ·  활성 {active}명  ·  비활성 {len(result)-active}명")
            self._status(message)
        else:
            self._uncertain()
            if isinstance(result, AuthError):
                self._status(str(result), error=True)
        self._update_controls()

    def _submit_registration(self):
        # Tkinter.Misc._register is the internal Tcl callback registrar.
        # Do not override it with an application event handler.
        if self._busy or not self._ready:
            return
        self._busy = True
        self._update_controls()
        for field in self.fields.values():
            set_invalid(field, False)
        username, name, password, confirmation = (
            self.fields[key].get() for key in ("username", "name", "password", "confirmation"))
        self._clear_secrets()
        try:
            result = self._invoke(lambda: self.on_register(username, name, password, confirmation))
        finally:
            password = confirmation = None
        if not self._alive():
            return
        self._busy = False
        if isinstance(result, AdminAccount):
            self._clear_all()
            self.fields["username"].focus_set()
            self.refresh("관리자 계정이 등록되었습니다.")
            return
        if isinstance(result, AuthError):
            self._status(str(result), error=True)
            key = ("username" if isinstance(result, DuplicateAdminUsername) else
                   "name" if isinstance(result, RegistrationInputError) and result.field == "display_name" else
                   "username" if isinstance(result, RegistrationInputError) else
                   "confirmation" if isinstance(result, PasswordConfirmationError) else
                   "password" if isinstance(result, PasswordPolicyError) else None)
            if key:
                set_invalid(self.fields[key])
                self.fields[key].focus_set()
        else:
            self._uncertain()
        self._update_controls()

    def _change_state(self, active):
        if self._busy or not self._ready:
            return
        target = self._selected()
        allowed = state_actions(target, sum(a.is_active for a in self._accounts.values()))
        if not allowed[0 if active else 1]:
            return
        self._busy = True
        self._update_controls()
        # Do not leave pending secrets around during a nested confirmation modal.
        self._clear_secrets()
        action = "활성화" if active else "비활성화"
        message = f"{target.username} 계정을 {action}하시겠습니까?"
        if not active and target.admin_id == self.session.admin_id:
            message += "\n현재 로그인 계정입니다. 변경 후 로그아웃됩니다."
        try:
            confirmed = confirm_save(self, self.theme, message, title="관리자 상태 변경")
        except tk.TclError:
            confirmed = False
        if not self._alive():
            return
        if not confirmed:
            self._busy = False
            self._update_controls()
            return
        result = self._invoke(lambda: self.on_set_active(target.admin_id, active))
        if not self._alive():
            return
        self._busy = False
        if type(result) is bool:
            self.refresh(f"계정이 {action}되었습니다." if result else "이미 요청한 상태입니다.")
            return
        if isinstance(result, AuthError):
            # Refresh after a rejected action; the list may be stale.
            self.refresh()
            if self._alive() and self._ready:
                self._status(str(result), error=True)
            return
        self._uncertain()
        self._update_controls()

    def _delete(self):
        if self._busy or not self._ready or self.on_delete is None or self.session.role != SUPER_ADMIN:
            return
        target = self._selected()
        if target is None or target.role != ADMIN or target.deleted_at is not None:
            return
        self._busy = True
        self._update_controls()
        self._clear_secrets()
        try:
            confirmed = confirm_delete(self, self.theme,
                f"{target.username} 계정을 삭제하시겠습니까?\n"
                "목록에서 제외되며 로그인 및 아이디 재사용이 불가능합니다. 기존 감사 이력은 보존됩니다.",
                title="관리자 계정 삭제")
        except tk.TclError:
            confirmed = False
        if not self._alive():
            return
        if not confirmed:
            self._busy = False
            self._update_controls()
            return
        result = self._invoke(lambda: self.on_delete(target.admin_id))
        if not self._alive():
            return
        self._busy = False
        if result is True:
            self.refresh("관리자 계정이 삭제되었습니다.")
        elif isinstance(result, AuthError):
            self.refresh()
            if self._alive() and self._ready:
                self._status(str(result), error=True)
        else:
            self._uncertain()
        self._update_controls()
