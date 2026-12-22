"""Read-only scrolling screen log; no system-file logging or DB access."""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from app.employee_gui.log_buffer import DEFAULT_MAX_ENTRIES, LogBuffer

BG = "#ffffff"
LEVEL_COLORS = {
    "info": "#1f2937",
    "check_in": "#166534",
    "check_out": "#1d4ed8",
    "warning": "#92400e",
    "error": "#b91c1c",
}


class LogView(tk.Frame):
    """Tk widget for a bounded list of chronological, color-coded messages.

    Calls must occur on the Tk thread. Every entry is rendered literally.
    """

    def __init__(self, master, *, max_entries: int = DEFAULT_MAX_ENTRIES):
        self.buffer = LogBuffer(max_entries)
        self._scroll_job = None
        super().__init__(master, bg=BG, highlightthickness=1,
                         highlightbackground="#d1d5db")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        family = tkfont.nametofont("TkDefaultFont", root=self).actual("family")
        self._heading_font = tkfont.Font(root=self, family=family, size=11, weight="bold")
        self._body_font = tkfont.Font(root=self, family=family, size=13)
        self._emphasis_font = tkfont.Font(root=self, family=family, size=13, weight="bold")

        tk.Label(self, text="처리 로그", font=self._heading_font, bg=BG,
                 fg="#475569", anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(12, 4))
        # A disabled Text is still scrollable and selectable, but cannot be edited.
        self.text = tk.Text(self, wrap="word", state="disabled", height=1, width=1,
                            bg=BG, fg=LEVEL_COLORS["info"], font=self._body_font,
                            relief="flat", borderwidth=0, highlightthickness=0,
                            padx=12, pady=5, spacing1=4, spacing3=4,
                            exportselection=False)
        self.text.grid(row=1, column=0, sticky="nsew", padx=(2, 0), pady=(0, 8))
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.scrollbar.grid(row=1, column=1, sticky="ns", padx=(0, 6), pady=(0, 8))
        self.text.configure(yscrollcommand=self.scrollbar.set)
        self.text.bind("<Configure>", self._queue_scroll, add="+")
        self.text.tag_configure("timestamp", foreground="#64748b")
        for level, color in LEVEL_COLORS.items():
            self.text.tag_configure(level, foreground=color,
                                    font=self._body_font if level == "info" else self._emphasis_font)

    def append(self, message: str, *, level: str = "info", timestamp: int | None = None):
        item, evicted = self.buffer.append(message, level=level, timestamp=timestamp)
        self.text.configure(state="normal")
        try:
            if evicted:
                self.text.delete("1.0", "2.0")
            self.text.insert("end", f"[{item.stamp}]  ", ("timestamp",))
            self.text.insert("end", item.message + "\n", (item.level,))
            self.text.yview_moveto(1.0)
        finally:
            self.text.configure(state="disabled")
        self._queue_scroll()
        return item

    def _queue_scroll(self, _event=None):
        # Tk Text line metrics change after layout/resize on Windows. A
        # coalesced idle scroll keeps the final real log line visible.
        if self._scroll_job is None:
            self._scroll_job = self.after_idle(self._scroll_to_bottom)

    def _scroll_to_bottom(self):
        self._scroll_job = None
        self.text.yview_moveto(1.0)
        self.text.see("end")

    def destroy(self):
        if self._scroll_job is not None:
            try:
                self.after_cancel(self._scroll_job)
            except tk.TclError:
                pass
            self._scroll_job = None
        super().destroy()
