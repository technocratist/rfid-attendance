"""Shared native Tk/ttk colors, fonts and button styles."""
import tkinter.font as tkfont
from tkinter import ttk

# Keep these public imports for existing pages and authentication views.
from app.gui.styles import (
    BG, WHITE, INK, MUTED, BORDER, NAV, NAV_TEXT, NAV_MUTED,
    NAV_HOVER, BLUE, BLUE_DARK, BLUE_LIGHT, NOTE, NOTE_INK,
)
from app.gui.components import label, panel


class Theme:
    def __init__(self, root):
        families = {str(f).casefold(): str(f) for f in tkfont.families(root)}
        family = next((families[name.casefold()] for name in
                       ("Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Apple SD Gothic Neo")
                       if name.casefold() in families), None)
        if not family:
            family = tkfont.nametofont("TkDefaultFont", root=root).actual("family")
        self.fonts = {}
        for key, size, weight in (
            ("small", 9, "normal"), ("body", 10, "normal"),
            ("nav", 10, "normal"), ("nav_bold", 10, "bold"),
            ("section", 11, "bold"), ("brand", 15, "bold"),
            ("title", 23, "bold"), ("card", 14, "bold"),
        ):
            self.fonts[key] = tkfont.Font(root=root, family=family, size=size, weight=weight)
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self.style = style

        # Narrow vertical track for the scrollable sidebar; no global ttk style mutation.
        style.configure("Admin.Sidebar.Vertical.TScrollbar", background=NAV_HOVER,
                        troughcolor=NAV, bordercolor=NAV, arrowcolor=NAV_MUTED,
                        lightcolor=NAV, darkcolor=NAV, width=10, arrowsize=9)

        style.configure("Admin.Nav.TButton", background=NAV, foreground=NAV_TEXT,
                        font=self.fonts["nav"], anchor="w", padding=(14, 9),
                        borderwidth=0, relief="flat", focuscolor="#7EA9FF",
                        focusthickness=2, lightcolor=NAV, darkcolor=NAV,
                        bordercolor=NAV)
        style.map("Admin.Nav.TButton", background=[("pressed", NAV_HOVER), ("active", NAV_HOVER)],
                  foreground=[("active", WHITE)])
        style.configure("Admin.Selected.TButton", background=BLUE, foreground=WHITE,
                        font=self.fonts["nav_bold"], anchor="w", padding=(14, 9),
                        borderwidth=0, relief="flat", focuscolor=WHITE,
                        focusthickness=2, lightcolor=BLUE, darkcolor=BLUE, bordercolor=BLUE)
        style.map("Admin.Selected.TButton", background=[("pressed", BLUE_DARK), ("active", BLUE_DARK)])

        style.configure("Admin.Primary.TButton", background=BLUE, foreground=WHITE,
                        font=self.fonts["nav_bold"], padding=(16, 9),
                        borderwidth=0, relief="flat", focuscolor=WHITE,
                        focusthickness=2, lightcolor=BLUE, darkcolor=BLUE, bordercolor=BLUE)
        style.map("Admin.Primary.TButton", background=[("pressed", BLUE_DARK), ("active", BLUE_DARK)])

        style.configure("Admin.Secondary.TButton", background=WHITE, foreground=BLUE_DARK,
                        font=self.fonts["nav_bold"], padding=(12, 9),
                        borderwidth=1, relief="flat", focuscolor=BLUE,
                        lightcolor=BORDER, darkcolor=BORDER, bordercolor=BORDER)
        style.map("Admin.Secondary.TButton", background=[("pressed", BLUE_LIGHT), ("active", BLUE_LIGHT)])
        style.configure("Admin.Password.TEntry", padding=(10, 8), fieldbackground=WHITE,
                        bordercolor=BORDER, foreground=INK, insertcolor=INK)

        style.configure("Admin.Tile.TButton", background=WHITE, foreground=BLUE_DARK,
                        font=self.fonts["card"], anchor="w", padding=(0, 4),
                        borderwidth=0, relief="flat", focuscolor=BLUE,
                        focusthickness=2, lightcolor=WHITE, darkcolor=WHITE, bordercolor=WHITE)
        style.map("Admin.Tile.TButton", background=[("pressed", BLUE_LIGHT), ("active", BLUE_LIGHT)])
