"""Scrollable navigation sidebar shared by the authenticated shell and preview."""
import tkinter as tk
from tkinter import ttk

from app.gui.styles import NAV, NAV_MUTED
from app.gui.components.widgets import label


def sidebar_menu_width(theme, pages):
    """Reserve room for Korean labels/buttons using actual font metrics."""
    nav_width = max((theme.fonts["nav_bold"].measure(page.title) for page in pages), default=0)
    return max(220, nav_width + 68, theme.fonts["brand"].measure("RFID 근태 관리") + 48)


class Sidebar(tk.Frame):
    def __init__(self, parent, theme, pages, navigate):
        super().__init__(parent, bg=NAV, bd=0)
        pages = tuple(pages)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.menu_width = sidebar_menu_width(theme, pages)
        self.canvas = tk.Canvas(self, width=self.menu_width, height=1, bg=NAV,
                                bd=0, highlightthickness=0, yscrollincrement=16)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                       style="Admin.Sidebar.Vertical.TScrollbar")
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.menu = tk.Frame(self.canvas, bg=NAV, bd=0)
        self.menu.columnconfigure(0, weight=1)
        self.window_id = self.canvas.create_window((0, 0), window=self.menu, anchor="nw",
                                                   width=self.menu_width)
        self.canvas.bind("<Configure>", self._resize_menu, add="+")
        self.menu.bind("<Configure>", self._update_scrollregion, add="+")
        self.buttons = {}
        self.selected_key = None
        self._bind_wheel(self.canvas)
        self._bind_wheel(self.menu)

        row = 0
        previous = None
        for spec in pages:
            if previous != spec.section:
                heading = label(self.menu, theme, spec.section, font="small", fg=NAV_MUTED, bg=NAV)
                heading.grid(row=row, column=0, sticky="w", padx=20,
                             pady=(19 if previous else 22, 7))
                self._bind_wheel(heading)
                row += 1
                previous = spec.section
            button = ttk.Button(self.menu, text=spec.title, style="Admin.Nav.TButton",
                                command=lambda key=spec.key: navigate(key), takefocus=True)
            button.grid(row=row, column=0, sticky="ew", padx=(12, 10), pady=(0, 3))
            self.buttons[spec.key] = button
            self._bind_wheel(button)
            button.bind("<FocusIn>", lambda event, key=spec.key: self.ensure_visible(key), add="+")
            row += 1
        self.menu.grid_rowconfigure(row, minsize=16)
        # The scrollbar is always allocated: scrollbar visibility changes
        # cannot make the header/sidebar widths jump.
        self.total_width = self.menu_width + self.scrollbar.winfo_reqwidth()

    def _resize_menu(self, event):
        self.canvas.itemconfigure(self.window_id, width=max(1, event.width))
        self._update_scrollregion()

    def _update_scrollregion(self, event=None):
        bounds = self.canvas.bbox(self.window_id)
        if bounds is not None:
            self.canvas.configure(scrollregion=bounds)

    def _bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._wheel, add="+")
        widget.bind("<Button-4>", self._wheel, add="+")
        widget.bind("<Button-5>", self._wheel, add="+")

    def _wheel(self, event):
        # Widgets are bound locally, never bind_all: future Treeviews keep
        # their own scrolling and no global callback survives logout.
        if getattr(event, "num", None) == 4:
            steps = -3
        elif getattr(event, "num", None) == 5:
            steps = 3
        else:
            delta = getattr(event, "delta", 0)
            if not delta:
                return "break"
            steps = -max(1, abs(delta) // 120) if delta > 0 else max(1, abs(delta) // 120)
        self.canvas.yview_scroll(steps, "units")
        return "break"

    def ensure_visible(self, key):
        button = self.buttons[key]
        top = button.winfo_y()
        bottom = top + button.winfo_height()
        total = max(1, self.menu.winfo_reqheight())
        viewport = self.canvas.winfo_height()
        if total <= viewport or viewport <= 1:
            return
        visible_top = self.canvas.canvasy(0)
        if top < visible_top:
            self.canvas.yview_moveto(max(0, top - 16) / total)
        elif bottom > visible_top + viewport:
            self.canvas.yview_moveto(min(total, bottom - viewport + 16) / total)

    def select(self, key, *, focus=True):
        if key not in self.buttons:
            raise KeyError(key)
        self.selected_key = key
        for route, button in self.buttons.items():
            button.configure(style="Admin.Selected.TButton" if route == key else "Admin.Nav.TButton")
        self.ensure_visible(key)
        if focus:
            self.buttons[key].focus_set()
