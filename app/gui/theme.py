"""Shared native Tk/ttk colors, fonts and button styles."""
import tkinter.font as tkfont
from tkinter import ttk

# Keep these public imports for existing pages and authentication views.
from app.gui.styles import (
    BG, WHITE, INK, MUTED, BORDER, NAV, NAV_TEXT, NAV_MUTED,
    NAV_HOVER, BLUE, BLUE_DARK, BLUE_LIGHT, NOTE, NOTE_INK,
)
from app.gui.components import label, panel
from app.gui.styles import FONT_SPECS
from app.gui.style_catalog import register_admin_styles


class Theme:
    def __init__(self, root):
        families = {str(f).casefold(): str(f) for f in tkfont.families(root)}
        family = next((families[name.casefold()] for name in
                       ("Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Apple SD Gothic Neo")
                       if name.casefold() in families), None)
        if not family:
            family = tkfont.nametofont("TkDefaultFont", root=root).actual("family")
        self.fonts = {}
        for key, size, weight in FONT_SPECS:
            self.fonts[key] = tkfont.Font(root=root, family=family, size=size, weight=weight)
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self.style = style

        register_admin_styles(style, self.fonts)
