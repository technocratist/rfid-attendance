"""Tk main-loop polling shared by the attendance and RFID event views.

Each tick uses a fresh, authenticated read snapshot via the existing loader.
No background thread, persistent SQLite connection, or session activity event.
"""
from datetime import datetime
import tkinter as tk

from app.gui.styles import MUTED, SUCCESS, DANGER
from app.infrastructure.system_clock import KST

LIVE_INTERVAL_MS = 2000


class AttendanceLiveRefresh:
    def __init__(self, owner, callback, interval_ms=LIVE_INTERVAL_MS):
        self.owner = owner
        self.callback = callback
        self.interval_ms = interval_ms
        self.running = False
        self._job = None
        # A destroyed cached page must not leave Tcl callbacks behind.
        owner.bind("<Destroy>", self._destroyed, add="+")

    def start(self):
        if not self.running:
            self.running = True
            self._schedule()

    def stop(self):
        self.running = False
        if self._job is not None:
            job, self._job = self._job, None
            try:
                self.owner.after_cancel(job)
            except tk.TclError:
                pass

    def _destroyed(self, event):
        if event.widget is self.owner:
            self.stop()

    def _schedule(self):
        if self.running and self._job is None:
            self._job = self.owner.after(self.interval_ms, self._tick)

    def _tick(self):
        self._job = None
        if not self.running:
            return
        try:
            self.callback()
        finally:
            # Schedule after completion, never accumulate polling callbacks.
            self._schedule()


def live_status(owner, state):
    """Optional label, kept separate from the existing query result/error text."""
    widget = owner.__dict__.get("live_label")
    if widget is None:
        return
    if state == "ok":
        now = datetime.now(KST).strftime("%H:%M:%S")
        message, color = f"자동 갱신 · 2초 · {now}", SUCCESS
    elif state == "editing":
        message, color = "자동 갱신 대기 · 검색 조건 적용 필요", MUTED
    elif state == "popup":
        message, color = "자동 갱신 일시 정지 · 상세/달력 열림", MUTED
    elif state == "error":
        message, color = "자동 갱신 실패 · 재시도 중", DANGER
    else:
        message, color = "", MUTED
    widget.configure(text=message, fg=color)


def start_live(owner):
    timer = owner.__dict__.get("_live_timer")
    if timer is not None:
        timer.start()


def stop_live(owner):
    timer = owner.__dict__.get("_live_timer")
    if timer is not None:
        timer.stop()
    owner._live_criteria = None
    live_status(owner, "off")


def popup_open(owner):
    return any(getattr(picker, "popup", None) is not None
               for picker in (owner.start_picker, owner.end_picker))


def replace_live_rows(table, rows, tags):
    """Preserve scroll and surviving selection with the shared stable-ID table."""
    tree = table.tree
    x, y = tree.xview()[0], tree.yview()[0]
    table.set_rows(rows)
    for iid, tag in tags:
        tree.item(iid, tags=(tag,))
    tree.xview_moveto(x)
    tree.yview_moveto(y)
