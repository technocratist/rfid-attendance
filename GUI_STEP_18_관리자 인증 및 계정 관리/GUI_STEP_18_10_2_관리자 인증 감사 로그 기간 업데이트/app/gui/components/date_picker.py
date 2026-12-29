"""Reusable, dependency-free Tk calendar picker for an inclusive date range.

The audit viewer supplies a dynamic KST maximum (today). No DB/authentication
work is performed here. A local grab keeps the calendar interaction scoped to
its parent; no nested mainloop or wait_window is used.
"""
from dataclasses import dataclass
from datetime import date, timedelta
import tkinter as tk

from app.gui.components.widgets import button, entry, label
from app.gui.styles import WHITE, INK, MUTED, BLUE, BLUE_LIGHT, BORDER, DISABLED_BG, DISABLED_INK
from app.infrastructure.system_clock import today_kst

MIN_DATE = date(1970, 1, 1)
MAX_DATE = date(9998, 12, 31)
WEEKDAYS = ("일", "월", "화", "수", "목", "금", "토")


@dataclass(frozen=True)
class CalendarDay:
    day: date
    in_month: bool
    selectable: bool


def month_start(day):
    return day.replace(day=1)


def shift_month(month, delta):
    """Return the first day of the requested month, or None at date limits."""
    index = month.year * 12 + month.month - 1 + delta
    year, zero_month = divmod(index, 12)
    if not MIN_DATE.year <= year <= MAX_DATE.year:
        return None
    return date(year, zero_month + 1, 1)


def allowed_month(month, earliest, latest):
    return (month is not None and earliest <= latest
            and month_start(earliest) <= month <= month_start(latest))


def calendar_days(month, earliest, latest):
    """Fixed six-row, Sunday-first grid; adjacent and out-of-range days disabled."""
    first = month_start(month)
    start = first - timedelta(days=(first.weekday() + 1) % 7)
    cells = []
    for index in range(42):
        day = start + timedelta(days=index)
        in_month = (day.year, day.month) == (first.year, first.month)
        cells.append(CalendarDay(day, in_month, in_month and earliest <= day <= latest))
    return tuple(cells)


def parse_selection(value, earliest, latest):
    """Only accept canonical, in-range dates; never overwrite an invalid value."""
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return day if day.isoformat() == value and earliest <= day <= latest else None


def initial_month(selected, today, earliest, latest):
    if selected is not None and earliest <= selected <= latest:
        return month_start(selected)
    return month_start(max(earliest, min(today, latest)))


class CalendarPopup(tk.Toplevel):
    def __init__(self, owner, theme, title, *, value, on_select, on_close,
                 max_date=today_kst, today=today_kst, earliest=MIN_DATE):
        self._on_close = on_close
        self._on_select = on_select
        self._max_date = max_date
        self._today = today
        self._earliest = earliest
        self._closed = False
        self._job = None
        self.day_buttons = {}
        super().__init__(owner)
        try:
            self.withdraw()
            self.title(title)
            self.transient(owner.winfo_toplevel())
            self.resizable(False, False)
            self.configure(bg=WHITE)
            self.protocol("WM_DELETE_WINDOW", self.destroy)
            self.bind("<Escape>", lambda event: self._escape(), add="+")
            self._value = value
            self._limits = self._current_limits()
            current, latest = self._limits
            self.selected = parse_selection(value, earliest, latest)
            self.month = initial_month(self.selected, current, earliest, latest)
            frame = tk.Frame(self, bg=WHITE, padx=8, pady=8)
            frame.pack(fill="both", expand=True)
            header = tk.Frame(frame, bg=WHITE)
            header.pack(fill="x", pady=(0, 5))
            header.columnconfigure(2, weight=1)
            self.nav_buttons = {}
            for col, delta, caption in ((0, -12, "«"), (1, -1, "‹"),
                                         (3, 1, "›"), (4, 12, "»")):
                widget = tk.Button(header, text=caption, width=3, font=theme.fonts["body"],
                                   bg=WHITE, fg=INK, disabledforeground=DISABLED_INK,
                                   relief="flat", bd=0, command=lambda d=delta: self.navigate(d))
                widget.grid(row=0, column=col, padx=1)
                self.nav_buttons[delta] = widget
            self.month_label = label(header, theme, "", font="section", fg=INK, bg=WHITE,
                                     width=13)
            self.month_label.configure(anchor="center")
            self.month_label.grid(row=0, column=2, sticky="ew")
            self.grid_frame = tk.Frame(frame, bg=WHITE)
            self.grid_frame.pack(fill="both", expand=True)
            for col, name in enumerate(WEEKDAYS):
                self.grid_frame.columnconfigure(col, weight=1, uniform="day")
                widget = label(self.grid_frame, theme, name, font="small", fg=MUTED, bg=WHITE)
                widget.configure(anchor="center")
                widget.grid(row=0, column=col, pady=(0, 3), sticky="ew")
            self._day_slots = []
            for index in range(42):
                row, col = divmod(index, 7)
                day_button = tk.Button(self.grid_frame, text="", width=3, bd=0,
                                       relief="flat", font=theme.fonts["body"],
                                       disabledforeground=DISABLED_INK, takefocus=True,
                                       highlightthickness=1, highlightbackground=WHITE,
                                       highlightcolor=BLUE, padx=4, pady=4)
                day_button.grid(row=row+1, column=col, sticky="nsew", padx=1, pady=1)
                self._day_slots.append(day_button)
            bottom = tk.Frame(frame, bg=WHITE)
            bottom.pack(fill="x", pady=(6, 0))
            self.today_button = button(bottom, "오늘", self.choose_today, variant="secondary")
            self.today_button.pack(side="left", padx=(0, 4))
            self.clear_button = button(bottom, "지우기", lambda: self.choose(None), variant="secondary")
            self.clear_button.pack(side="left")
            button(bottom, "닫기", self.destroy, variant="secondary").pack(side="right")
            self._render()
            self.update_idletasks()
            # Keep the popup on-screen, preferring below its invoking field.
            width, height = self.winfo_reqwidth(), self.winfo_reqheight()
            left, top = owner.winfo_rootx(), owner.winfo_rooty()
            x = min(max(0, left), max(0, self.winfo_screenwidth()-width))
            y = top + owner.winfo_height()
            if y + height > self.winfo_screenheight():
                y = max(0, top-height)
            self.geometry(f"+{x}+{y}")
            self.deiconify()
            self.update_idletasks()
            self.grab_set()
            self.focus_set()
            self._job = self.after(1000, self._tick)
        except BaseException:
            self.destroy()
            raise

    def _current_limits(self):
        return self._today(), min(self._max_date(), MAX_DATE)

    def _render(self):
        current, latest = self._limits
        if not allowed_month(self.month, self._earliest, latest):
            self.month = initial_month(self.selected, current, self._earliest, latest)
        self.month_label.configure(text=f"{self.month.year}년 {self.month.month}월")
        for delta, widget in self.nav_buttons.items():
            target = shift_month(self.month, delta)
            widget.configure(state="normal" if allowed_month(target, self._earliest, latest) else "disabled")
        self.day_buttons.clear()
        for cell, widget in zip(calendar_days(self.month, self._earliest, latest), self._day_slots):
            chosen = cell.selectable and cell.day == self.selected
            today = cell.selectable and cell.day == current
            bg = (DISABLED_BG if not cell.selectable else BLUE if chosen
                  else BLUE_LIGHT if today else WHITE)
            fg = WHITE if chosen else BLUE if today else INK
            widget.configure(text=str(cell.day.day), bg=bg, fg=fg,
                             activebackground=BLUE_LIGHT, activeforeground=INK,
                             highlightbackground=bg, state="normal" if cell.selectable else "disabled",
                             command=lambda day=cell.day: self.choose(day))
            self.day_buttons[cell.day] = widget
        self.today_button.state(["!disabled" if self._earliest <= current <= latest else "disabled"])

    def _refresh_limits(self):
        limits = self._current_limits()
        if limits != self._limits:
            self._limits = limits
            self._render()

    def _tick(self):
        self._job = None
        if not self._closed:
            self._refresh_limits()
            self._job = self.after(1000, self._tick)

    def navigate(self, delta):
        if self._closed:
            return False
        self._refresh_limits()
        target = shift_month(self.month, delta)
        if not allowed_month(target, self._earliest, self._limits[1]):
            return False
        self.month = target
        self._render()
        return True

    def choose_today(self):
        return self.choose(self._today())

    def choose(self, day):
        if self._closed:
            return False
        self._refresh_limits()
        # Recheck the clock even if the button was rendered before midnight or
        # before a backward system-clock correction.
        if day is not None and (type(day) is not date or not self._earliest <= day <= self._limits[1]):
            return False
        self._on_select("" if day is None else day.isoformat())
        self.destroy()
        return True

    def _escape(self):
        self.destroy()
        return "break"

    def destroy(self):
        if self._closed:
            return
        self._closed = True
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        try:
            if self.grab_current() is self:
                self.grab_release()
        except tk.TclError:
            pass
        try:
            super().destroy()
        finally:
            self._on_close(self)


class DatePicker(tk.Frame):
    """A readonly date input with a small calendar popup; blank means no limit."""
    def __init__(self, parent, theme, variable, *, title="날짜 선택",
                 before_open=None, max_date=today_kst, today=today_kst, earliest=MIN_DATE):
        super().__init__(parent, bg=WHITE)
        self.theme = theme
        self.variable = variable
        self.title_text = title
        self.before_open = before_open
        self.max_date = max_date
        self.today = today
        self.earliest = earliest
        self.popup = None
        self.columnconfigure(0, weight=1)
        self.field = entry(self, theme, textvariable=variable, width=11, state="readonly",
                           cursor="hand2")
        self.field.grid(row=0, column=0, sticky="ew")
        self.arrow = button(self, "▾", self.open, variant="secondary", width=2)
        self.arrow.grid(row=0, column=1, sticky="ns")
        for sequence in ("<Button-1>", "<Return>", "<space>", "<Down>"):
            self.field.bind(sequence, self._activate, add="+")

    def _activate(self, event):
        self.open()
        return "break"

    def open(self):
        if self.popup is not None:
            self.popup.lift()
            return self.popup
        if self.before_open is not None and not self.before_open(self):
            return None
        self.popup = CalendarPopup(self, self.theme, self.title_text,
                                   value=self.variable.get(), on_select=self.variable.set,
                                   on_close=self._popup_closed, max_date=self.max_date,
                                   today=self.today, earliest=self.earliest)
        return self.popup

    def _popup_closed(self, popup):
        if self.popup is popup:
            self.popup = None

    def close(self):
        if self.popup is not None:
            self.popup.destroy()

    def destroy(self):
        self.close()
        super().destroy()
