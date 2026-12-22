"""STEP 16.3.2: simple employee-only UI shell; no RFID or DB processing."""
from collections.abc import Callable
from typing import Literal
import tkinter as tk
from tkinter import font as tkfont

from app.employee_gui.log_buffer import DEFAULT_MAX_ENTRIES
from app.employee_gui.log_view import LogView

EmployeeAction = Literal["CHECK_IN", "CHECK_OUT"]
BG = "#f3f4f6"
PREVIEW_STATUS = "화면 테스트  ·  DB / RFID 미연동"
PREVIEW_START = "화면 테스트 모드입니다. 출퇴근 기록은 저장되지 않습니다."


class EmployeeAttendanceWindow:
    """Two explicit action buttons, read-only log and compact status line.

    The optional on_action callback is only a UI intent notification.
    Selection/timers, HID parsing, service calls and device state are deliberately
    not implemented until the subsequent steps. The default callback only logs
    preview clicks and never reports a successful attendance transition.
    """

    def __init__(self, root: tk.Tk, *,
                 on_action: Callable[[EmployeeAction], None] | None = None,
                 max_log_entries: int = DEFAULT_MAX_ENTRIES):
        self.root = root
        self._on_action = self._preview_action if on_action is None else on_action

        root.title("RFID 출퇴근 관리")
        root.configure(bg=BG)
        root.minsize(640, 420)
        root.geometry("900x600")
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(0, weight=2, minsize=124)
        root.grid_rowconfigure(1, weight=3, minsize=158)
        # Status row intentionally keeps its natural height.
        root.grid_rowconfigure(2, weight=0)

        family = tkfont.nametofont("TkDefaultFont", root=root).actual("family")
        self.button_font = tkfont.Font(root=root, family=family, size=30, weight="bold")
        self.status_font = tkfont.Font(root=root, family=family, size=10)

        self.buttons_frame = tk.Frame(root, bg=BG)
        self.buttons_frame.grid(row=0, column=0, sticky="nsew", padx=20, pady=(20, 12))
        self.buttons_frame.grid_rowconfigure(0, weight=1)
        self.buttons_frame.grid_columnconfigure(0, weight=1, uniform="actions")
        self.buttons_frame.grid_columnconfigure(1, weight=1, uniform="actions")

        self.check_in_button = self._make_button("출근", "CHECK_IN", "#15803d", "#166534")
        self.check_out_button = self._make_button("퇴근", "CHECK_OUT", "#2563eb", "#1d4ed8")
        self.check_in_button.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.check_out_button.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.buttons_frame.bind("<Configure>", self._resize_button_font, add="+")

        self.log_view = LogView(root, max_entries=max_log_entries)
        self.log_view.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 8))

        self.status_var = tk.StringVar(master=root, value=PREVIEW_STATUS)
        self.status_label = tk.Label(root, textvariable=self.status_var, bg=BG,
                                     fg="#475569", font=self.status_font, anchor="w")
        self.status_label.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 12))
        self.append_log(PREVIEW_START)

    def _make_button(self, label: str, action: EmployeeAction, color: str, active: str) -> tk.Button:
        return tk.Button(self.buttons_frame, text=label, command=lambda: self._on_action(action),
                         font=self.button_font, bg=color, fg="#ffffff",
                         activebackground=active, activeforeground="#ffffff",
                         relief="flat", borderwidth=0, highlightthickness=2,
                         highlightbackground=BG, highlightcolor="#334155",
                         cursor="hand2", takefocus=True, padx=8, pady=8)

    def _resize_button_font(self, event):
        # Equal-width buttons grow with the grid; cap font size for very large windows.
        size = max(22, min(44, int(min(event.width / 24, event.height / 4.5))))
        if int(self.button_font.cget("size")) != size:
            self.button_font.configure(size=size)

    def _preview_action(self, action: EmployeeAction):
        label = "출근" if action == "CHECK_IN" else "퇴근"
        self.append_log(f"{label} 버튼 클릭  ·  화면 테스트 (저장 없음)")

    def append_log(self, message: str, *, level: str = "info", timestamp: int | None = None):
        return self.log_view.append(message, level=level, timestamp=timestamp)

    def set_status(self, message: str):
        self.status_var.set(message)
