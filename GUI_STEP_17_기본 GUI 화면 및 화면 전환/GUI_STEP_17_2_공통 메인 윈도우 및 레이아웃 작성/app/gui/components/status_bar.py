"""Status display only. Real DB/system status providers are added in STEP 17.7."""
import tkinter as tk

from app.gui.styles import WHITE, BORDER, MUTED, INK
from app.gui.components.widgets import label


class StatusBar(tk.Frame):
    def __init__(self, parent, theme, *, state, detail, authenticated=False):
        super().__init__(parent, bg=WHITE, bd=0)
        self.columnconfigure(1, weight=1)
        tk.Frame(self, bg=BORDER, height=1, bd=0).grid(row=0, column=0, columnspan=2, sticky="ew")
        self.state_label = label(self, theme, font="small", bg=WHITE)
        self.state_label.grid(row=1, column=0, sticky="w", padx=20, pady=8)
        self.detail_label = label(self, theme, font="small", fg=MUTED, bg=WHITE)
        self.detail_label.grid(row=1, column=1, sticky="e", padx=20, pady=8)
        self.set_status(state, detail, authenticated=authenticated)

    def set_status(self, state, detail, *, authenticated=False):
        self.state_label.configure(text=state, fg="#167447" if authenticated else INK)
        self.detail_label.configure(text=detail)
