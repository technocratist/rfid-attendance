"""Shared footer: navigation feedback, last checked metadata and live KST."""
import time
import tkinter as tk

from app.gui.styles import WHITE, BORDER, MUTED, INK
from app.gui.components.widgets import label
from app.gui.system_status_view import clock_text


class StatusBar(tk.Frame):
    def __init__(self, parent, theme, *, state, detail, authenticated=False):
        super().__init__(parent, bg=WHITE, bd=0)
        self._clock_job = None
        self._clock_now = None
        self.columnconfigure(1, weight=1)
        tk.Frame(self, bg=BORDER, height=1, bd=0).grid(row=0, column=0, columnspan=3, sticky="ew")
        self.state_label = label(self, theme, font="small", bg=WHITE)
        self.state_label.grid(row=1, column=0, sticky="w", padx=20, pady=8)
        self.detail_label = label(self, theme, font="small", fg=MUTED, bg=WHITE)
        self.detail_label.grid(row=1, column=1, sticky="e", padx=12, pady=8)
        self.clock_label = label(self, theme, font="small", fg=MUTED, bg=WHITE)
        self.set_status(state, detail, authenticated=authenticated)

    def set_status(self, state, detail, *, authenticated=False):
        self.state_label.configure(text=state, fg="#167447" if authenticated else INK)
        self.detail_label.configure(text=detail)

    def start_clock(self, *, now=time.time):
        self.stop_clock()
        self._clock_now = now
        self.clock_label.grid(row=1, column=2, sticky="e", padx=(4, 20), pady=8)
        self._tick()

    def _tick(self):
        self._clock_job = None
        self.clock_label.configure(text=clock_text(int(self._clock_now())))
        self._clock_job = self.after(1000, self._tick)

    def stop_clock(self):
        if self._clock_job is not None:
            self.after_cancel(self._clock_job)
            self._clock_job = None

    def destroy(self):
        self.stop_clock()
        super().destroy()
