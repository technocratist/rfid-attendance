"""DB-free preview of the shared shell and navigation lifecycle."""
import tkinter as tk

from app.gui.components.header import HeaderAction
from app.gui.components.widgets import label, panel
from app.gui.navigation import NavigationModel
from app.gui.page_navigator import PageNavigator, PageRecoveryError, PageTransitionError
from app.gui.pages.base import BasePage
from app.gui.styles import BG, WHITE, MUTED
from app.gui.theme import Theme
from app.gui.window_layout import MainLayout, configure_main_window


class PreviewPage(BasePage):
    """Static preview content, never a protected business page."""
    def __init__(self, parent, theme, spec, navigate):
        super().__init__(parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        card = panel(self)
        card.grid(row=0, column=0, sticky="nsew")
        label(card, theme, spec.title, font="card", bg=WHITE).pack(
            anchor="w", padx=22, pady=(22, 7))
        text = label(card, theme, "공통 레이아웃 확인용 화면입니다. 실제 데이터를 사용하지 않습니다.",
                     fg=MUTED, bg=WHITE)
        text.pack(anchor="w", fill="x", padx=22, pady=(0, 16))
        text.bind("<Configure>", lambda event: text.configure(wraplength=max(1, event.width)), add="+")
        for planned in spec.planned:
            line = label(card, theme, "• " + planned, bg=WHITE)
            line.pack(anchor="w", fill="x", padx=22, pady=3)
            line.bind("<Configure>", lambda event, widget=line:
                      widget.configure(wraplength=max(1, event.width)), add="+")


class LayoutPreview(tk.Frame):
    def __init__(self, root, *, dashboard=False, system=False):
        super().__init__(root, bg=BG, bd=0)
        self.pack(fill="both", expand=True)
        self.theme = Theme(root)
        self.navigation = NavigationModel()
        self.dashboard = dashboard
        self.system = system
        self.layout = MainLayout(
            self, self.theme, self.navigation.pages, self.show_page,
            actions=(HeaderAction("close", "닫기", root.destroy, primary=True),),
            state="레이아웃 미리보기", detail="DB 미접속 · 업무 처리 없음",
        )
        self.layout.pack(fill="both", expand=True)
        self.navigator = PageNavigator(
            self.navigation,
            self._create_page,
            self.layout.show_selection,
        )
        try:
            if system:
                self.layout.status_bar.start_clock()
            self.navigator.show("system" if system else "home")
            configure_main_window(root, self.layout,
                                  title=("RFID 관리자 GUI | STEP 17.7 시스템 상태 미리보기" if system
                                         else "RFID 관리자 GUI | STEP 17.6 대시보드 미리보기" if dashboard
                                         else "RFID 관리자 GUI | STEP 17.3 화면 전환 미리보기"))
        except BaseException:
            self.destroy()
            raise

    def _create_page(self, spec):
        if self.system and spec.key == "system":
            from app.gui.system_status_view import sample_status
            from app.gui.pages.system import SystemPage
            return SystemPage(self.layout.content, self.theme, spec, self.show_page,
                              status_loader=sample_status, preview=True)
        if self.dashboard and spec.key == "home":
            from app.gui.dashboard_view import sample_summary
            from app.gui.pages.home import HomePage
            return HomePage(self.layout.content, self.theme, spec, self.show_page,
                            summary_loader=sample_summary, preview=True)
        return PreviewPage(self.layout.content, self.theme, spec, self.show_page)

    def show_page(self, key):
        try:
            changed = self.navigator.show(key)
        except PageRecoveryError as exc:
            self.layout.status_bar.detail_label.configure(text=str(exc))
            return False
        except PageTransitionError as exc:
            self.layout.status_bar.detail_label.configure(text=str(exc))
            return False
        if changed:
            self.layout.status_bar.detail_label.configure(text="DB 미접속 · 업무 처리 없음")
        return changed

    def destroy(self):
        navigator = getattr(self, "navigator", None)
        if navigator is not None:
            navigator.close()
        super().destroy()
