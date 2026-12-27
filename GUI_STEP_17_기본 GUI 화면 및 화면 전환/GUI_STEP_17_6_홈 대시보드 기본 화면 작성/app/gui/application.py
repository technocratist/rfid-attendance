"""Main Tk window and lazy, reusable page navigation."""
import tkinter as tk
from functools import partial

from app.gui.navigation import NavigationModel
from app.gui.page_navigator import PageNavigator, PageTransitionError, PageRecoveryError
from app.models.auth import AuthError
from app.gui.page_registry import build_page_factories
from app.gui.theme import BG, Theme
from app.gui.components.header import HeaderAction
from app.gui.window_layout import MainLayout, configure_main_window


class AdminApplication(tk.Frame):
    def __init__(self, root, *, authorize, on_logout, on_change_password, initial="home", factories=None, context=None):
        authorize()  # Fail before constructing any protected widgets.
        self.context = context
        self.authorize = authorize
        self.on_logout = on_logout
        self.on_change_password = on_change_password
        super().__init__(root, bg=BG, bd=0)
        self.root = root
        self.theme = Theme(root)
        self.navigation = NavigationModel(initial=initial)
        self._factories = build_page_factories()
        overrides = dict(factories or {})
        if set(overrides) - set(self._factories):
            raise ValueError("Factory provided for an unknown page")
        self._factories.update(overrides)
        if context is not None and "home" not in overrides:
            from app.services.dashboard_service import DashboardService
            service = DashboardService(context.settings.db_path, context.auth)
            self._factories["home"] = partial(self._factories["home"], summary_loader=service.load)
        self.pack(fill="both", expand=True)
        self.layout = MainLayout(
            self, self.theme, self.navigation.pages, self.show_page,
            actions=(HeaderAction("password", "비밀번호 변경", self.on_change_password),
                     HeaderAction("logout", "로그아웃", self.on_logout, primary=True)),
            state="관리자 인증 완료", detail="시스템 상태 점검: 미연동", authenticated=True,
        )
        self.layout.pack(fill="both", expand=True)
        self.header = self.layout.header
        self.sidebar = self.layout.sidebar
        self.status_bar = self.layout.status_bar
        self.content = self.layout.content
        # Stable public attributes used by existing views/controllers/tests.
        self.nav_buttons = self.sidebar.buttons
        self.title_label = self.header.title_label
        self.description_label = self.header.description_label
        self.password_button = self.header.buttons["password"]
        self.logout_button = self.header.buttons["logout"]

        self.navigator = PageNavigator(self.navigation, self._create_page, self.layout.show_selection)
        self.pages = self.navigator.pages
        self._navigation_error_detail = None
        self._initializing = True
        try:
            self.show_page(initial)
            configure_main_window(root, self.layout, title="RFID 출퇴근 관리 | 관리자")
        except BaseException:
            self.destroy()
            raise
        finally:
            self._initializing = False

    @property
    def active_key(self):
        return self.navigator.active_key

    def _create_page(self, spec):
        # Remove widgets left behind by a partially failed constructor.
        before = set(self.content.winfo_children())
        try:
            return self._factories[spec.key](self.content, self.theme, spec, self.show_page)
        except Exception:
            for child in self.content.winfo_children():
                if child not in before:
                    child.destroy()
            raise

    def show_page(self, key):
        """Authorize every request, then delegate the protected transition."""
        try:
            self.authorize()
        except AuthError as exc:
            if self._initializing:
                raise
            self.on_logout(str(exc))
            return False
        try:
            changed = self.navigator.show(key)
        except PageRecoveryError as exc:
            if self._initializing:
                raise
            # The navigator has already destroyed its cached pages.
            self.on_logout(str(exc))
            return False
        except PageTransitionError as exc:
            if self._initializing:
                raise
            detail = self.status_bar.detail_label
            if self._navigation_error_detail is None:
                self._navigation_error_detail = detail.cget("text")
            detail.configure(text=str(exc))
            return False
        if changed and self._navigation_error_detail is not None:
            self.status_bar.detail_label.configure(text=self._navigation_error_detail)
            self._navigation_error_detail = None
        return changed

    def destroy(self):
        navigator = getattr(self, "navigator", None)
        if navigator is not None:
            navigator.close()
        super().destroy()
