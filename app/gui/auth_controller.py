"""Authentication gate for the Tk admin shell. No protected view before login."""
from tkinter import Misc, TclError

from app.services.admin_session_access import AdminSessionAccess
from app.services.login_lock_status import remaining_login_lock_seconds
from app.gui.application import AdminApplication
from app.gui.page_navigator import PageTransitionError
from app.gui.auth_views import LoginFrame, PasswordChangeDialog, RegistrationFrame
from app.gui.admin_accounts_view import AdminAccountsDialog
from app.gui.session_activity import SessionActivityTracker
from app.models.auth import (AuthError, AuthSetupRequired, AuthUnavailable,
                             RegistrationClosed, SessionRequired, AdminPermissionDenied, can_manage_accounts, SUPER_ADMIN, LoginLocked)


SESSION_CHECK_INTERVAL_MS = 5000


class AuthController:
    def __init__(self, root, auth, *, initial="home", context=None):
        if context is not None and context.auth is not auth:
            raise ValueError("Admin context and authentication service must match")
        self.context = context
        self.root = root
        self.auth = auth
        self.initial = initial
        self.login_frame = None
        self.registration_frame = None
        self.app = None
        self.dialog = None
        self._session_access = None
        self._session_check_job = None
        self._dialog_token = None
        self._activity_tracker = (SessionActivityTracker(root, self._record_activity)
                                  if isinstance(root, Misc) else None)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._show_initial()

    def _clear_session_binding(self):
        self._session_access = None
        self._dialog_token = None
        if self._activity_tracker is not None:
            self._activity_tracker.stop()
        if self._session_check_job is not None:
            try:
                self.root.after_cancel(self._session_check_job)
            except TclError:
                pass
            self._session_check_job = None

    def _logout_bound(self, access, message="", *, reason="AUTH_ERROR"):
        # A delayed callback from a previous login must not affect a new one.
        if self._session_access is access:
            self.show_login(message, reason=reason)

    def _schedule_session_check(self, access):
        if self._session_access is access and self.app is not None:
            self._session_check_job = self.root.after(
                min(SESSION_CHECK_INTERVAL_MS, access.idle_remaining_ms()),
                lambda: self._check_session(access))

    def _check_session(self, access):
        if self._session_access is not access or self.app is None:
            return
        self._session_check_job = None
        try:
            access.require_session()
            self._schedule_session_check(access)
        except AuthError as exc:
            self._logout_bound(access, str(exc))
        except Exception:
            self._logout_bound(access, "관리자 세션을 확인할 수 없습니다. 다시 로그인하세요.")

    def _record_activity(self, access):
        # Ignore stale callbacks and suppress input on an expired screen.
        if self._session_access is not access or self.app is None:
            return "break"
        try:
            access.record_activity()
        except AuthError as exc:
            self._logout_bound(access, str(exc))
            return "break"
        except Exception:
            self._logout_bound(access, "관리자 세션을 확인할 수 없습니다. 다시 로그인하세요.")
            return "break"
        return None

    def _destroy_views(self):
        self._clear_session_binding()
        for name in ("dialog", "app", "login_frame", "registration_frame"):
            view = getattr(self, name)
            if view is not None:
                if view.winfo_exists():
                    view.destroy()
                setattr(self, name, None)

    def _show_initial(self):
        """Choose signup only after the Service confirms an empty account table."""
        self.auth.logout()
        try:
            registration_open = self.auth.can_register_first_admin()
        except AuthError as exc:
            # Do not interpret DB/limiter errors as an empty database.
            self.show_login(str(exc), blocked=True)
            return
        if registration_open:
            self._show_registration()
        else:
            self.show_login()

    def _size_for(self, view, width, height):
        self.root.update_idletasks()
        self.root.minsize(max(width, view.winfo_reqwidth()),
                          max(height, view.winfo_reqheight()))

    def _show_registration(self):
        self._destroy_views()
        self.root.title("RFID 출퇴근 관리 | 최초 관리자 회원가입")
        self.root.minsize(760, 610)
        self.root.geometry("860x660")
        self.registration_frame = RegistrationFrame(self.root, self.submit_registration)
        self._size_for(self.registration_frame, 760, 610)

    def submit_registration(self, username, display_name, password, confirmation):
        # Stale callbacks cannot reopen the public signup route.
        if self.registration_frame is None or not self.registration_frame.winfo_exists():
            return RegistrationClosed()
        try:
            self.auth.register_first_admin(username, display_name, password, confirmation)
        except RegistrationClosed as exc:
            # A second running GUI may have committed while this form was open.
            self.show_login(str(exc))
            return None
        except AuthUnavailable as exc:
            # Commit status or DB availability may be uncertain. Recheck;
            # never leave registration available when the read is inconclusive.
            try:
                still_open = self.auth.can_register_first_admin()
            except AuthError as status_error:
                self.show_login(str(status_error), blocked=True)
                return None
            if not still_open:
                self.show_login("최초 관리자 등록 상태가 변경되었습니다. 로그인 상태를 확인하세요.")
                return None
            return exc
        except AuthError as exc:
            return exc
        # A successful registration does not grant a session. This also removes
        # all registration widgets; a fresh startup will see the existing row.
        self.show_login("최초 관리자 계정 등록이 완료되었습니다. 등록한 아이디와 비밀번호로 로그인하세요.")
        return None

    def _login_lock_remaining(self):
        seconds = remaining_login_lock_seconds(self.auth.db_path)
        if seconds == 0:
            # Do not re-enable a form if account/DB readiness changed during lock.
            self.auth.check_ready()
        return seconds

    def show_login(self, message="", *, blocked=False, reason="MANUAL"):
        self.auth.logout(reason=reason)
        if self.auth.last_logout_audit_failed is True:
            message = (message + "\n" if message else "") + "세션은 종료되었으나 감사 로그 저장에 실패했습니다. DB 상태를 확인하세요."
        self._destroy_views()
        self.root.title("RFID 출퇴근 관리 | 관리자 로그인")
        self.root.minsize(760, 500)
        self.root.geometry("860x560")
        ready = not blocked
        locked_seconds = 0
        if ready:
            try:
                self.auth.check_ready()
                locked_seconds = remaining_login_lock_seconds(self.auth.db_path)
            except AuthSetupRequired:
                ready = False
                message = (message + "\n" if message else "") + "최초 관리자 설정 상태를 확인하려면 프로그램을 다시 실행하세요."
            except AuthError as exc:
                ready = False
                message = (message + "\n" if message else "") + str(exc)
        self.login_frame = LoginFrame(self.root, self.submit_login, ready=ready, message=message)
        if ready and locked_seconds > 0:
            self.login_frame.start_login_lock(locked_seconds, self._login_lock_remaining, notice=message)
        self._size_for(self.login_frame, 760, 500)

    def submit_login(self, username, password):
        if self.login_frame is None or not self.login_frame.ready:
            return "현재 로그인할 수 없습니다. 관리자 인증 상태를 확인하세요."
        try:
            session = self.auth.login(username, password)
        except LoginLocked as exc:
            self.auth.logout()
            if self.login_frame is not None and self.login_frame.winfo_exists():
                self.login_frame.start_login_lock(exc.seconds, self._login_lock_remaining)
            return str(exc)
        except AuthError as exc:
            self.auth.logout()
            return str(exc)
        except Exception:
            self.auth.logout()
            return "인증 처리 중 오류가 발생했습니다. 프로그램을 다시 실행하세요."
        # Construction is allowed only after identity authentication succeeds.
        # A failed constructor may have created partial protected widgets.
        before = None
        try:
            before = set(self.root.winfo_children())
            access = AdminSessionAccess(self.auth, session)
            self._session_access = access
            self.app = AdminApplication(
                self.root, authorize=access.require_session,
                on_logout=lambda message=None: self._logout_bound(
                    access, message or "로그아웃되었습니다. 다시 로그인하세요.",
                    reason="MANUAL" if message is None else "AUTH_ERROR"),
                on_change_password=lambda: self.open_change(expected_access=access),
                on_manage_accounts=(lambda: self.open_accounts(expected_access=access))
                    if can_manage_accounts(session.role) else None,
                initial=self.initial, context=self.context)
            access.require_session()
            if self._activity_tracker is not None:
                self._activity_tracker.start(access)
            self._schedule_session_check(access)
        except Exception as exc:
            self._clear_session_binding()
            self.auth.logout(reason="AUTH_ERROR")
            self.app = None
            try:
                if before is None:
                    raise RuntimeError("Cannot verify protected view cleanup")
                for child in self.root.winfo_children():
                    if child not in before:
                        child.destroy()
            except Exception:
                # If cleanup cannot be confirmed, close rather than leave
                # partially initialized protected screens visible.
                self.close()
                return None
            if isinstance(exc, (AuthError, PageTransitionError)):
                return str(exc)
            return "관리자 화면을 열 수 없습니다. 다시 시도하거나 프로그램을 재실행하세요."
        if self.login_frame is not None:
            self.login_frame.destroy()
            self.login_frame = None
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        return None

    def open_accounts(self, *, expected_access=None):
        access = self._session_access
        if access is None or self.app is None:
            return
        if expected_access is not None and access is not expected_access:
            return
        try:
            access.require_manager()
        except AdminPermissionDenied:
            return
        except AuthError as exc:
            self._logout_bound(access, str(exc))
            return
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        token = object()
        self._dialog_token = token
        before = set(self.root.winfo_children())
        try:
            self.dialog = AdminAccountsDialog(
                self.root, self.app.theme, access.session,
                on_list=lambda: self._account_operation(
                    access, token, access.list_admin_accounts),
                on_register=lambda username, name, password, confirmation: self._account_operation(
                    access, token, lambda: access.register_additional_admin(username, name, password, confirmation)),
                on_set_active=lambda target, active: self._set_account_state(access, token, target, active),
                **({"on_delete": lambda target: self._account_operation(
                    access, token, lambda: access.delete_admin_account(target))}
                   if access.session.role == SUPER_ADMIN else {}),
            )
            # The view must be assigned before the first protected callback.
            self.dialog.refresh()
        except Exception:
            # Remove a partially constructed modal before returning to login.
            try:
                for child in self.root.winfo_children():
                    if child not in before:
                        child.destroy()
            except Exception:
                self.close()
                return
            self._logout_bound(access, "관리자 계정 화면을 열 수 없습니다. 다시 로그인하세요.")

    def _account_operation(self, access, token, operation):
        if (self._session_access is not access or token is not self._dialog_token
                or self.dialog is None or not self.dialog.winfo_exists()):
            return SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        try:
            return operation()
        except (SessionRequired, AuthUnavailable) as exc:
            self._logout_bound(access, str(exc))
            return None
        except AuthError as exc:
            return exc
        except Exception:
            self._logout_bound(access, "계정 처리 결과를 확인할 수 없습니다. 다시 로그인하세요.")
            return None

    def _set_account_state(self, access, token, target, active):
        changed = self._account_operation(
            access, token, lambda: access.set_admin_active(target, is_active=active))
        if changed is True and target == access.session.admin_id and active is False:
            self._logout_bound(access, "현재 관리자 계정이 비활성화되었습니다. 다른 활성 관리자로 로그인하세요.")
            return None
        return changed

    def open_change(self, *, expected_access=None):
        access = self._session_access
        if access is None or self.app is None:
            return
        if expected_access is not None and expected_access is not access:
            return
        try:
            access.require_session()
        except AuthError as exc:
            self._logout_bound(access, str(exc))
            return
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        token = object()
        self._dialog_token = token
        self.dialog = PasswordChangeDialog(
            self.root, self.app.theme,
            lambda current, new, confirmation: self.submit_change(
                current, new, confirmation, expected_access=access, dialog_token=token))

    def submit_change(self, current, new, confirmation=None, *, expected_access=None, dialog_token=None):
        access = self._session_access
        if (access is None or expected_access is not access or
                dialog_token is None or self._dialog_token is not dialog_token or
                self.dialog is None or not self.dialog.winfo_exists()):
            return SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        try:
            access.change_password(current, new, confirmation)
        except (SessionRequired, AuthUnavailable) as exc:
            self._logout_bound(access, str(exc))
            return None
        except AuthError as exc:
            return exc  # Typed, safe form-feedback error.
        except Exception:
            self._logout_bound(access, "비밀번호 변경 결과를 확인할 수 없습니다. 다시 로그인하세요.")
            return None
        self._logout_bound(access, "비밀번호 변경이 완료되었습니다. 새 비밀번호로 다시 로그인하세요.")
        return None

    def close(self):
        self.auth.logout(reason="APP_CLOSED")
        self._destroy_views()
        self.root.destroy()
