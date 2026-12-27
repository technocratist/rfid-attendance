"""DB-free preview using the shared shell, never the protected AdminApplication."""
import tkinter as tk

from app.gui.components.header import HeaderAction
from app.gui.components.widgets import label, panel
from app.gui.navigation import NavigationModel
from app.gui.styles import BG, WHITE, MUTED
from app.gui.theme import Theme
from app.gui.window_layout import MainLayout, configure_main_window


class LayoutPreview(tk.Frame):
    def __init__(self, root):
        super().__init__(root, bg=BG, bd=0)
        self.pack(fill="both", expand=True)
        self.theme = Theme(root)
        self.navigation = NavigationModel()
        self.layout = MainLayout(
            self, self.theme, self.navigation.pages, self.show_page,
            actions=(HeaderAction("close", "닫기", root.destroy, primary=True),),
            state="레이아웃 미리보기", detail="DB 미접속 · 업무 처리 없음",
        )
        self.layout.pack(fill="both", expand=True)
        self.show_page("home")
        configure_main_window(root, self.layout,
                              title="RFID 관리자 GUI | STEP 17.2 레이아웃 미리보기")

    def show_page(self, key):
        spec = self.navigation.resolve(key)
        self.navigation.select(key)
        # Independent, static preview content; never load an actual page
        # factory or create an authentication context.
        for child in self.layout.content.winfo_children():
            child.destroy()
        card = panel(self.layout.content)
        card.grid(row=0, column=0, sticky="nsew")
        label(card, self.theme, spec.title, font="card", bg=WHITE).pack(
            anchor="w", padx=22, pady=(22, 7))
        text = label(card, self.theme, "공통 레이아웃 확인용 화면입니다. 실제 데이터를 사용하지 않습니다.",
                     fg=MUTED, bg=WHITE)
        text.pack(anchor="w", fill="x", padx=22, pady=(0, 16))
        text.bind("<Configure>", lambda event: text.configure(wraplength=max(1, event.width)), add="+")
        for planned in spec.planned:
            line = label(card, self.theme, "• " + planned, bg=WHITE)
            line.pack(anchor="w", fill="x", padx=22, pady=3)
            line.bind("<Configure>", lambda event, widget=line:
                      widget.configure(wraplength=max(1, event.width)), add="+")
        self.layout.show_selection(spec)
        return True
