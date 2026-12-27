"""Common main-window header: page heading, branding and supplied actions."""
from dataclasses import dataclass
from typing import Callable
import tkinter as tk
from tkinter import ttk

from app.gui.styles import WHITE, INK, MUTED, BORDER
from app.gui.components.widgets import label


@dataclass(frozen=True)
class HeaderAction:
    key: str
    text: str
    command: Callable[[], None]
    primary: bool = False


class HeaderBar(tk.Frame):
    def __init__(self, parent, theme, *, brand_width, actions=()):
        super().__init__(parent, bg=WHITE, bd=0)
        self.columnconfigure(0, minsize=brand_width)
        self.columnconfigure(1, weight=1)
        brand = tk.Frame(self, bg=WHITE, bd=0)
        brand.grid(row=0, column=0, sticky="w", padx=20, pady=14)
        label(brand, theme, "RFID 근태 관리", font="brand", fg=INK, bg=WHITE).pack(anchor="w")
        label(brand, theme, "관리자 콘솔", font="small", fg=MUTED, bg=WHITE).pack(
            anchor="w", pady=(3, 0))

        self.titlebox = tk.Frame(self, bg=WHITE, bd=0)
        self.titlebox.grid(row=0, column=1, sticky="ew", padx=(24, 10), pady=14)
        self.title_label = label(self.titlebox, theme, font="title", bg=WHITE)
        self.title_label.pack(anchor="w", fill="x")
        self.description_label = label(self.titlebox, theme, fg=MUTED, bg=WHITE)
        self.description_label.pack(anchor="w", fill="x", pady=(3, 0))
        self.titlebox.bind("<Configure>", self._wrap_headings, add="+")

        self.action_frame = tk.Frame(self, bg=WHITE, bd=0)
        self.action_frame.grid(row=0, column=2, sticky="e", padx=(0, 20), pady=14)
        self.buttons = {}
        for action in actions:
            if action.key in self.buttons:
                raise ValueError("Duplicate header action")
            button = ttk.Button(self.action_frame, text=action.text, command=action.command,
                                style="Admin.Primary.TButton" if action.primary else "Admin.Secondary.TButton")
            button.pack(side="left", padx=(0, 8))
            self.buttons[action.key] = button
        tk.Frame(self, bg=BORDER, height=1, bd=0).grid(row=1, column=0, columnspan=3, sticky="ew")

    def _wrap_headings(self, event):
        # Only adjust wrap length if the allocated width actually changed.
        # A narrow window can wrap a description instead of cropping controls.
        width = max(1, event.width)
        for widget in (self.title_label, self.description_label):
            if widget.winfo_pixels(widget.cget("wraplength")) != width:
                widget.configure(wraplength=width)

    def set_page(self, spec):
        self.title_label.configure(text=spec.title)
        self.description_label.configure(text=spec.description)
