import tkinter as tk

from app.gui.theme import BG


class BasePage(tk.Frame):
    """Page lifecycle for future refresh/cleanup hooks; no database access here."""
    def __init__(self, parent, theme, spec, navigate):
        super().__init__(parent, bg=BG, bd=0)
        self.theme = theme
        self.spec = spec
        self.navigate = navigate

    def on_show(self):
        """Called when a page becomes visible; override in future pages."""

    def on_hide(self):
        """Called before a visible page is hidden; override in future pages."""

    def on_close(self):
        """Release page-owned resources before destruction (including logout)."""
