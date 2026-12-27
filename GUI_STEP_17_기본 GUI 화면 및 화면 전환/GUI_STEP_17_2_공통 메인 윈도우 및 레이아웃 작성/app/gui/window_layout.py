"""Common visual shell, not an authentication gate or a page controller."""
import tkinter as tk

from app.gui.components.header import HeaderBar
from app.gui.components.sidebar import Sidebar
from app.gui.components.status_bar import StatusBar
from app.gui.layout_metrics import choose_window_bounds
from app.gui.styles import BG


class MainLayout(tk.Frame):
    """Header and footer span the full window; only the center grows."""
    def __init__(self, parent, theme, pages, navigate, *, actions=(),
                 state, detail, authenticated=False):
        super().__init__(parent, bg=BG, bd=0)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        self.sidebar = Sidebar(self, theme, pages, navigate)
        self.sidebar.grid(row=1, column=0, sticky="nsew")
        self.header = HeaderBar(self, theme, brand_width=self.sidebar.total_width, actions=actions)
        self.header.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.workspace = tk.Frame(self, bg=BG, bd=0)
        self.workspace.grid(row=1, column=1, sticky="nsew")
        self.workspace.columnconfigure(0, weight=1)
        self.workspace.rowconfigure(0, weight=1)

        self.content = tk.Frame(self.workspace, bg=BG, bd=0)
        self.content.grid(row=0, column=0, sticky="nsew", padx=24, pady=20)
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)
        self.status_bar = StatusBar(self, theme, state=state, detail=detail,
                                    authenticated=authenticated)
        self.status_bar.grid(row=2, column=0, columnspan=2, sticky="ew")

    def show_selection(self, spec, *, focus=True):
        self.header.set_page(spec)
        self.sidebar.select(spec.key, focus=focus)


def configure_main_window(root, layout, *, title):
    """Size from the current screen and requested shell metrics."""
    root.title(title)
    root.configure(bg=BG)
    root.resizable(True, True)
    root.update_idletasks()
    bounds = choose_window_bounds(root.winfo_screenwidth(), root.winfo_screenheight(),
                                  requested_width=layout.winfo_reqwidth(),
                                  requested_height=layout.winfo_reqheight())
    root.minsize(bounds.min_width, bounds.min_height)
    root.geometry(bounds.geometry)
    root.update_idletasks()
    if layout.sidebar.selected_key is not None:
        layout.sidebar.ensure_visible(layout.sidebar.selected_key)
    return bounds
