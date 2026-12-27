from tkinter import ttk

from app.gui.pages.base import BasePage
from app.gui.theme import WHITE, MUTED, label, panel


class PlaceholderPage(BasePage):
    """Scaffold for a future functional management page, no inert data controls."""
    def __init__(self, parent, theme, spec, navigate):
        super().__init__(parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)
        card = panel(self)
        card.grid(row=0, column=0, sticky="ew")

        label(card, theme, "기능 연결 준비 중", font="card", bg=WHITE).pack(
            anchor="w", padx=24, pady=(23, 6))
        note = label(card, theme, "이번 단계에서는 화면 이동만 확인할 수 있습니다.",
                     fg=MUTED, bg=WHITE)
        note.pack(anchor="w", fill="x", padx=24, pady=(0, 24))
        note.bind("<Configure>", lambda event: note.configure(wraplength=max(1, event.width-2)))
        label(card, theme, "연결 예정 기능", font="section", bg=WHITE).pack(
            anchor="w", padx=24, pady=(0, 8))
        for item in spec.planned:
            label(card, theme, "•  " + item, bg=WHITE).pack(anchor="w", padx=24, pady=(0, 7))
        self.home_button = ttk.Button(card, text="홈으로 이동", style="Admin.Primary.TButton",
                                      command=lambda: navigate("home"), takefocus=True)
        self.home_button.pack(anchor="w", padx=24, pady=(20, 24))
