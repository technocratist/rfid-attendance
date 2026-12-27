"""Main Tk window and lazy, reusable page navigation."""
import tkinter as tk

from app.gui.navigation import NavigationModel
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
        self.pages = {}
        self.active_key = None
        self.pack(fill="both", expand=True)
        self.layout = MainLayout(
            self, self.theme, self.navigation.pages, self.show_page,
            actions=(HeaderAction("password", "비밀번호 변경", self.on_change_password),
                     HeaderAction("logout", "로그아웃", self.on_logout, primary=True)),
            state="관리자 인증 완료", detail="업무 DB 상태: 조회 미연동", authenticated=True,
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

        self._initializing = True
        try:
            self.show_page(initial)
            configure_main_window(root, self.layout, title="RFID 출퇴근 관리 | 관리자")
        except BaseException:
            self.destroy()
            raise
        finally:
            self._initializing = False

    def show_page(self, key):
        """Resolve first; create once, then hide/show with explicit lifecycle hooks."""
        try:
            self.authorize()
        except AuthError as exc:
            if self._initializing:
                raise
            self.on_logout(str(exc))
            return False
        spec = self.navigation.resolve(key)
        if key == self.active_key:
            return False
        if key not in self.pages:
            factory = self._factories[key]
            self.pages[key] = factory(self.content, self.theme, spec, self.show_page)
        page = self.pages[key]
        if self.active_key is not None:
            old = self.pages[self.active_key]
            old.on_hide()
            old.grid_remove()
        page.grid(row=0, column=0, sticky="nsew")
        self.active_key = key
        self.navigation.select(key)
        self.layout.show_selection(spec)
        page.on_show()
        return True
