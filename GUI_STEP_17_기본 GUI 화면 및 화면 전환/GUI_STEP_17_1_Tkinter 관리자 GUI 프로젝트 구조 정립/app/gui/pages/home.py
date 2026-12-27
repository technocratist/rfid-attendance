import tkinter as tk
from tkinter import ttk

from app.gui.navigation import PAGES
from app.gui.pages.base import BasePage
from app.gui.theme import BG, WHITE, MUTED, NOTE, NOTE_INK, label, panel


class HomePage(BasePage):
    """Real navigation shortcuts, without fabricated attendance data."""
    def __init__(self, parent, theme, spec, navigate):
        super().__init__(parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)

        notice = panel(self, bg=NOTE, border="#EBD8A7")
        notice.grid(row=0, column=0, sticky="ew", pady=(0, 26))
        label(notice, theme, "연결 전 안내", font="section", fg=NOTE_INK, bg=NOTE).pack(
            anchor="w", padx=18, pady=(12, 4))
        detail = label(notice, theme,
                       "현재는 화면 이동만 지원하며 실제 데이터를 조회하거나 변경하지 않습니다.",
                       fg=NOTE_INK, bg=NOTE)
        detail.pack(anchor="w", fill="x", padx=18, pady=(0, 13))
        detail.bind("<Configure>", lambda event: detail.configure(wraplength=max(1, event.width-2)))

        label(self, theme, "자주 사용하는 화면", font="section").grid(row=1, column=0, sticky="w", pady=(0, 12))
        grid = tk.Frame(self, bg=BG)
        grid.grid(row=2, column=0, sticky="ew")
        grid.columnconfigure(0, weight=1, uniform="tiles")
        grid.columnconfigure(1, weight=1, uniform="tiles")
        self.shortcuts = {}
        specs = {page.key: page for page in PAGES}
        for index, key in enumerate(("employees", "cards", "attendance", "audit")):
            target = specs[key]
            tile = panel(grid)
            tile.grid(row=index//2, column=index%2, sticky="nsew",
                      padx=(0, 8) if index%2 == 0 else (8, 0), pady=(0, 16))
            button = ttk.Button(tile, text=target.title + "  ›", style="Admin.Tile.TButton",
                                command=lambda route=key: navigate(route), takefocus=True)
            button.pack(anchor="w", fill="x", padx=18, pady=(15, 3))
            self.shortcuts[key] = button
            text = label(tile, theme, target.description, fg=MUTED, bg=WHITE)
            text.pack(anchor="w", fill="x", padx=18, pady=(0, 18))
            text.bind("<Configure>", lambda event, widget=text: widget.configure(wraplength=max(1, event.width-2)))
