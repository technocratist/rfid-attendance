"""Authentication gate for the Tk admin shell. No protected view before login."""
from app.gui.application import AdminApplication
from app.gui.page_navigator import PageTransitionError
from app.gui.auth_views import LoginFrame, PasswordChangeDialog
from app.models.auth import AuthError, AuthSetupRequired, AuthUnavailable, SessionRequired


class AuthController:
    def __init__(self, root, auth, *, initial="home", context=None):
        if context is not None and context.auth is not auth:
            raise ValueError("Admin context and authentication service must match")
        self.context = context
        self.root = root
        self.auth = auth
        self.initial = initial
        self.login_frame = None
        self.app = None
        self.dialog = None
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.show_login()

    def _destroy_views(self):
        for name in ("dialog", "app", "login_frame"):
            view = getattr(self, name)
            if view is not None:
                if view.winfo_exists():
                    view.destroy()
                setattr(self, name, None)

    def show_login(self, message=""):
        self.auth.logout()
        self._destroy_views()
        self.root.title("RFID 출퇴근 관리 | 관리자 로그인")
        self.root.minsize(720, 440)
        self.root.geometry("820x500")
        ready = True
        try:
            self.auth.check_ready()
        except AuthSetupRequired:
            ready = False
            message = "최초 설정이 필요합니다. 콘솔에서 scripts.init_admin을 실행한 뒤 이 창을 다시 여세요."
        except AuthError as exc:
            ready = False
            message = str(exc)
        self.login_frame = LoginFrame(self.root, self.submit_login, ready=ready, message=message)
        self.root.update_idletasks()
        self.root.minsize(max(720, self.login_frame.winfo_reqwidth()),
                          max(440, self.login_frame.winfo_reqheight()))

    def submit_login(self, password):
        try:
            self.auth.login(password)
            self.app = AdminApplication(self.root, authorize=self.auth.require_session,
                                        on_logout=self.show_login, on_change_password=self.open_change,
                                        initial=self.initial, context=self.context)
        except (AuthError, PageTransitionError) as exc:
            self.auth.logout()
            return str(exc)
        if self.login_frame is not None:
            self.login_frame.destroy()
            self.login_frame = None
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        return None

    def open_change(self):
        try:
            self.auth.require_session()
        except AuthError as exc:
            self.show_login(str(exc))
            return
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        self.dialog = PasswordChangeDialog(self.root, self.app.theme, self.submit_change)

    def submit_change(self, current, new):
        try:
            self.auth.change_password(current, new)
        except (SessionRequired, AuthUnavailable) as exc:
            self.show_login(str(exc))
            return None
        except AuthError as exc:
            return str(exc)
        self.show_login("비밀번호 변경이 완료되었습니다. 새 비밀번호로 다시 로그인하세요.")
        return None

    def close(self):
        self.auth.logout()
        self._destroy_views()
        self.root.destroy()
