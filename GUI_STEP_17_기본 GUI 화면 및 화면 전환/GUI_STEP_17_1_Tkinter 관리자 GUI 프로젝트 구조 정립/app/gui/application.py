"""Main Tk window and lazy, reusable page navigation."""
import tkinter as tk
from tkinter import ttk

from app.gui.navigation import NavigationModel
from app.models.auth import AuthError
from app.gui.page_registry import build_page_factories
from app.gui.theme import BG, WHITE, INK, MUTED, BORDER, NAV, NAV_MUTED, Theme, label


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
        self.nav_buttons = {}

        root.title("RFID 출퇴근 관리 | 관리자")
        root.configure(bg=BG)
        root.geometry("1180x740")
        root.minsize(960, 650)
        self.pack(fill="both", expand=True)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_workspace()
        self._initializing = True
        try:
            self.show_page(initial)
        except BaseException:
            self.destroy()
            raise
        finally:
            self._initializing = False
        root.update_idletasks()
        # Increase minimum width for large fonts/DPI without fixed text clipping.
        root.minsize(max(960, self.winfo_reqwidth()), max(650, self.winfo_reqheight()))

    def _build_sidebar(self):
        sidebar = tk.Frame(self, bg=NAV, bd=0)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(20, weight=1)

        brand = tk.Frame(sidebar, bg=NAV, bd=0)
        brand.grid(row=0, column=0, sticky="ew", padx=24, pady=(26, 24))
        label(brand, self.theme, "RFID 근태 관리", font="brand", fg=WHITE, bg=NAV).pack(anchor="w")
        label(brand, self.theme, "관리자 콘솔", fg=NAV_MUTED, bg=NAV, font="small").pack(anchor="w", pady=(5,0))

        row = 1
        previous = None
        for spec in self.navigation.pages:
            if previous != spec.section:
                label(sidebar, self.theme, spec.section, font="small", fg=NAV_MUTED, bg=NAV).grid(
                    row=row, column=0, sticky="w", padx=24,
                    pady=(16 if previous else 0, 8))
                row += 1
                previous = spec.section
            button = ttk.Button(sidebar, text=spec.title, style="Admin.Nav.TButton",
                                command=lambda key=spec.key: self.show_page(key), takefocus=True)
            button.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 3))
            self.nav_buttons[spec.key] = button
            row += 1
        # Sidebar width follows actual font metrics (Korean text at high DPI).
        sidebar.grid_columnconfigure(0, minsize=max(222, self.theme.fonts["brand"].measure("RFID 근태 관리")+48,
                                                    max(self.theme.fonts["nav_bold"].measure(p.title)
                                                        for p in self.navigation.pages)+68))

    def _build_workspace(self):
        workspace = tk.Frame(self, bg=BG, bd=0)
        workspace.grid(row=0, column=1, sticky="nsew")
        workspace.columnconfigure(0, weight=1)
        workspace.rowconfigure(1, weight=1)

        header = tk.Frame(workspace, bg=WHITE, bd=0)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        titlebox = tk.Frame(header, bg=WHITE, bd=0)
        titlebox.grid(row=0, column=0, sticky="ew", padx=30, pady=(22, 20))
        self.title_label = label(titlebox, self.theme, font="title", bg=WHITE)
        self.title_label.pack(anchor="w")
        self.description_label = label(titlebox, self.theme, fg=MUTED, bg=WHITE)
        self.description_label.pack(anchor="w", pady=(5, 0))

        actions = tk.Frame(header, bg=WHITE)
        actions.grid(row=0, column=1, sticky="ne", padx=(0, 28), pady=25)
        self.password_button = ttk.Button(actions, text="비밀번호 변경", style="Admin.Secondary.TButton",
                                          command=self.on_change_password)
        self.password_button.pack(side="left", padx=(0, 8))
        self.logout_button = ttk.Button(actions, text="로그아웃", style="Admin.Primary.TButton",
                                        command=self.on_logout)
        self.logout_button.pack(side="left")
        tk.Frame(header, bg=BORDER, height=1).grid(row=1, column=0, columnspan=2, sticky="ew")

        self.content = tk.Frame(workspace, bg=BG, bd=0)
        self.content.grid(row=1, column=0, sticky="nsew", padx=30, pady=26)
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)

        footer = tk.Frame(workspace, bg=WHITE, bd=0, highlightthickness=1,
                          highlightbackground=BORDER, highlightcolor=BORDER)
        footer.grid(row=2, column=0, sticky="ew")
        label(footer, self.theme, "관리자 인증 완료 · 업무 데이터 미연동", font="small",
              fg=MUTED, bg=WHITE).pack(anchor="w", padx=30, pady=11)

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
        self.title_label.configure(text=spec.title)
        self.description_label.configure(text=spec.description)
        for route, button in self.nav_buttons.items():
            button.configure(style="Admin.Selected.TButton" if route == key else "Admin.Nav.TButton")
        page.on_show()
        # Avoid focus sticking to a now-hidden page shortcut.
        self.nav_buttons[key].focus_set()
        return True
