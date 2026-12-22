"""Employee attendance UI; database/RFID controller is separate."""
from collections.abc import Callable
import math
import time
import tkinter as tk
from tkinter import font as tkfont

from app.employee_gui.button_state import ButtonState, EmployeeAction, ProcessingRequest, SelectionState
from app.employee_gui.click_feedback import ClickFeedback
from app.employee_gui.log_buffer import DEFAULT_MAX_ENTRIES
from app.employee_gui.log_view import LogView
from app.employee_gui.rounded_button import RoundedButton, CHECK_IN_PALETTE, CHECK_OUT_PALETTE

BG = "#f3f4f6"
PREVIEW_STATUS = "화면 테스트  ·  DB / RFID 미연동"
PREVIEW_START = "화면 테스트 모드입니다. 출퇴근 기록은 저장되지 않습니다."


class EmployeeAttendanceWindow:
    """One selection at a time. Only the future RFID controller consumes it.

    on_action is an optional notification of a new selection, not a service call.
    begin_processing/finish_processing are hooks for STEP 16.3.4. All methods
    touching widgets must run on the Tk thread.
    """

    def __init__(self, root: tk.Tk, *,
                 on_action: Callable[[EmployeeAction], None] | None = None,
                 max_log_entries: int = DEFAULT_MAX_ENTRIES,
                 timeout_seconds: float = 10.0, monotonic=time.monotonic,
                 sound: bool = True, feedback=None, preview: bool = True,
                 status_suffix: str | None = None, startup_message: str | None = None,
                 operating_status: str | None = None):
        self.root = root
        self._on_action = on_action
        self.selection = SelectionState(timeout_seconds=timeout_seconds, monotonic=monotonic)
        self.feedback = ClickFeedback(enabled=sound) if feedback is None else feedback
        self._timeout_job = self._audio_job = self._focus_job = None
        self._timer_generation = 0
        self._closed = False
        self.preview = preview
        self.status_suffix = PREVIEW_STATUS if status_suffix is None else status_suffix
        self._blocked_message = None

        root.title("RFID 출퇴근 관리")
        root.configure(bg=BG)
        root.minsize(640, 460 if operating_status is not None else 420)
        root.geometry("900x600")
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(0, weight=2, minsize=124)
        root.grid_rowconfigure(1, weight=3, minsize=158)
        root.grid_rowconfigure(2, weight=0)

        family = tkfont.nametofont("TkDefaultFont", root=root).actual("family")
        self.button_font = tkfont.Font(root=root, family=family, size=42, weight="bold")
        self.hint_font = tkfont.Font(root=root, family=family, size=12, weight="bold")
        self.status_font = tkfont.Font(root=root, family=family, size=10)

        self.buttons_frame = tk.Frame(root, bg=BG)
        self.buttons_frame.grid(row=0, column=0, sticky="nsew", padx=20, pady=(20, 12))
        self.buttons_frame.grid_rowconfigure(0, weight=1)
        self.buttons_frame.grid_columnconfigure(0, weight=1, uniform="actions")
        self.buttons_frame.grid_columnconfigure(1, weight=1, uniform="actions")

        self.check_in_button = self._make_button("출근", "CHECK_IN", CHECK_IN_PALETTE)
        self.check_out_button = self._make_button("퇴근", "CHECK_OUT", CHECK_OUT_PALETTE)
        self.check_in_button.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.check_out_button.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.buttons_frame.bind("<Configure>", self._resize_button_font, add="+")

        self.log_view = LogView(root, max_entries=max_log_entries)
        self.log_view.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 8))
        self.status_var = tk.StringVar(master=root, value=self.status_suffix)
        self.status_label = tk.Label(root, textvariable=self.status_var, bg=BG,
                                     fg="#475569", font=self.status_font, anchor="w")
        self.rfid_focus = None
        if not preview:
            # A mapped, native focus target receives the keyboard-wedge input
            # even when top-level focus behaves differently on Windows.
            self.rfid_status_var = tk.StringVar(master=root, value="RFID 입력 대기")
            self.rfid_focus = tk.Entry(root, textvariable=self.rfid_status_var,
                                       state="readonly", takefocus=True,
                                       readonlybackground="#ffffff", fg="#334155",
                                       font=self.status_font, relief="solid", borderwidth=1)
            self.rfid_focus.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 5))
            root.grid_rowconfigure(3, weight=0)
        self.status_label.grid(row=3 if not preview else 2, column=0,
                               sticky="ew", padx=20, pady=(0, 5 if operating_status is not None else 12))
        self.operating_var = None
        if operating_status is not None:
            self.operating_var = tk.StringVar(master=root, value=operating_status)
            system_label = tk.Label(root, textvariable=self.operating_var, bg=BG,
                                    fg="#475569", font=self.status_font, anchor="w",
                                    justify="left", wraplength=600)
            system_label.grid(row=4 if not preview else 3, column=0,
                              sticky="ew", padx=20, pady=(0, 12))
            system_label.bind("<Configure>", lambda event: self._wrap_status(system_label, event), add="+")
            self.status_label.configure(justify="left", wraplength=600)
            self.status_label.bind("<Configure>", lambda event: self._wrap_status(self.status_label, event), add="+")
        self.append_log(PREVIEW_START if startup_message is None else startup_message)

        # A child losing focus to another widget is normal; only cancel when
        # no widget in this top-level retains focus (or the window is unmapped).
        root.bind("<FocusOut>", self._focus_out, add="+")
        root.bind("<Unmap>", self._unmapped, add="+")
        root.bind("<Escape>", self._escape, add="+")
        root.bind("<Destroy>", self._destroyed, add="+")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._render()

    @staticmethod
    def _wrap_status(label, event):
        width = max(100, event.width-4)
        if int(label.cget("wraplength")) != width:
            label.configure(wraplength=width)

    @property
    def state(self):
        return self.selection.state

    @property
    def intent_token(self):
        """Unique armed selection generation; no selection/blocked => None."""
        if self._closed or self._blocked_message or self.selection.selected_action is None:
            return None
        return self._timer_generation

    def set_rfid_status(self, message):
        if self.rfid_focus is not None and not self._closed:
            self.rfid_status_var.set(message)

    def set_operating_status(self, message):
        if self.operating_var is not None and not self._closed:
            self.operating_var.set(message)

    def play_result_sound(self, outcome):
        # Preview has click-only feedback. Live GUI supplies shared audio.
        request = getattr(self.feedback, "request_result", None)
        if request is not None and not self._closed:
            request(outcome)
            self._schedule_audio_poll()

    def set_selection_listener(self, callback):
        self._on_action = callback

    def block_input(self, message):
        self._blocked_message = message
        self.selection.cancel()
        self._schedule_timeout()
        self._render()

    def _make_button(self, label, action, palette):
        return RoundedButton(self.buttons_frame, label=label, command=lambda: self.select(action),
                             palette=palette, font=self.button_font, hint_font=self.hint_font, bg=BG)

    def _resize_button_font(self, event):
        # Tk point size follows OS display scaling. Aim for 32–64pt and
        # allow a smaller size only when a high-DPI/short window would clip.
        scale = max(1.0, float(self.root.tk.call("tk", "scaling")))
        available = max(1, int(min(event.width / 12, event.height * .42) / scale))
        fit = int(max(1, event.height - self.hint_font.metrics("linespace") - 22) / (scale * 1.25))
        size = max(18, min(64, max(32, available), fit))
        if int(self.button_font.cget("size")) != size:
            self.button_font.configure(size=size)
            self.check_in_button._redraw()
            self.check_out_button._redraw()

    @staticmethod
    def _label(action):
        return "출근" if action == "CHECK_IN" else "퇴근"

    def _render(self):
        selected = self.selection.selected_action
        busy = self.state == ButtonState.PROCESSING
        current = self.selection.request.action if busy else selected
        for action, button in (("CHECK_IN", self.check_in_button), ("CHECK_OUT", self.check_out_button)):
            button.set_visual(selected=action == current, enabled=not busy and not self._blocked_message,
                              processing=busy and action == current)
        if self._blocked_message:
            text = self._blocked_message
        elif busy:
            text = f"{self._label(current)} 처리 중"
        elif selected:
            text = f"{self._label(selected)} 선택 · 카드를 태그해주세요"
        else:
            text = "출근 또는 퇴근 버튼을 눌러주세요"
        self.set_status(f"{text}  |  {self.status_suffix}")

    def select(self, action: EmployeeAction):
        if self._closed or self._blocked_message:
            return "BLOCKED"
        expired = self.selection.expire()
        if expired:
            self.append_log("카드 입력 시간이 지나 선택이 취소되었습니다.", level="warning")
        result = self.selection.click(action)
        if result == "BLOCKED":
            return result
        self._schedule_timeout()
        self._render()
        label = self._label(action)
        if result == "SELECTED":
            self.append_log(f"{label} 버튼 선택 · 카드 태그 대기" + (" (화면 테스트)" if self.preview else ""))
        else:
            self.append_log(f"{label} 버튼 선택 취소")
        self.feedback.request()
        self._schedule_audio_poll()
        if result == "SELECTED" and self._on_action is not None:
            try:
                self._on_action(action)
            except Exception:
                self.cancel_selection("버튼 선택 처리 오류로 취소되었습니다.", level="error")
        return result

    def _cancel_job(self, attr):
        job = getattr(self, attr)
        if job is not None:
            setattr(self, attr, None)
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def _schedule_timeout(self):
        self._cancel_job("_timeout_job")
        self._timer_generation += 1
        generation = self._timer_generation
        remaining = self.selection.remaining()
        if remaining is not None and not self._closed:
            self._timeout_job = self.root.after(max(1, math.ceil(remaining*1000)),
                lambda: self._on_timeout(generation))

    def _on_timeout(self, generation):
        if self._closed or generation != self._timer_generation:
            return
        self._timeout_job = None
        if self.selection.expire():
            self._render()
            self.append_log("카드 입력 시간이 지나 선택이 취소되었습니다.", level="warning")
        self._schedule_timeout()

    def _schedule_audio_poll(self):
        if self._audio_job is None and not self._closed:
            self._audio_job = self.root.after(80, self._poll_audio)

    def _poll_audio(self):
        self._audio_job = None
        if self._closed:
            return
        if self.feedback.take_warning():
            self.append_log("비프음을 재생할 수 없습니다. 화면을 확인하세요." if not self.preview else "버튼 비프음을 재생할 수 없습니다. 화면을 확인하세요.", level="warning")
        if self.feedback.busy:
            self._schedule_audio_poll()
        elif self.feedback.take_warning():
            # Completion may race the first warning check on this Tk tick.
            self.append_log("비프음을 재생할 수 없습니다. 화면을 확인하세요." if not self.preview else "버튼 비프음을 재생할 수 없습니다. 화면을 확인하세요.", level="warning")

    def cancel_selection(self, message="버튼 선택이 취소되었습니다.", *, level="info"):
        if self._closed or not self.selection.cancel():
            return False
        self._schedule_timeout()
        self._render()
        self.append_log(message, level=level)
        return True

    def _focus_out(self, _event):
        if not self._closed and self._focus_job is None:
            self._focus_job = self.root.after_idle(self._check_window_focus)

    def _check_window_focus(self):
        self._focus_job = None
        if self._closed:
            return
        try:
            focus = self.root.focus_displayof()
            active = focus is not None and focus.winfo_toplevel() == self.root
        except tk.TclError:
            active = False
        if not active:
            self.cancel_selection("창 포커스가 해제되어 선택이 취소되었습니다.")

    def _unmapped(self, event):
        if event.widget == self.root and not self._closed:
            self.cancel_selection("창이 숨겨져 선택이 취소되었습니다.")

    def _escape(self, _event):
        self.cancel_selection()
        return "break"

    def begin_processing(self) -> ProcessingRequest | None:
        """Consume a valid selection once; never invoke Service implicitly."""
        if self._closed or self._blocked_message:
            return None
        was_selected = self.selection.selected_action is not None
        request = self.selection.begin_processing()
        expired = was_selected and request is None and self.state == ButtonState.IDLE
        if expired:
            self.append_log("카드 입력 시간이 지나 선택이 취소되었습니다.", level="warning")
        if request is not None or expired:
            self._schedule_timeout()
            self._render()
        return request

    def finish_processing(self, request: ProcessingRequest) -> bool:
        """Release only the matching in-flight request on success OR failure."""
        if self._closed or not self.selection.finish_processing(request):
            return False
        self._schedule_timeout()
        self._render()
        return True

    def append_log(self, message: str, *, level: str = "info", timestamp: int | None = None):
        return self.log_view.append(message, level=level, timestamp=timestamp)

    def set_status(self, message: str):
        self.status_var.set(message)

    def _cleanup(self):
        if self._closed:
            return
        self._closed = True
        self._timer_generation += 1
        for attr in ("_timeout_job", "_audio_job", "_focus_job"):
            self._cancel_job(attr)
        self.feedback.close()

    def _destroyed(self, event):
        if event.widget == self.root:
            self._cleanup()

    def close(self):
        self._cleanup()
        self.root.destroy()
