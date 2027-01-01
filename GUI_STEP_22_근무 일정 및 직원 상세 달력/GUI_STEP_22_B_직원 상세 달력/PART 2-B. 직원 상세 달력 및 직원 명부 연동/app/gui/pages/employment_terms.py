"""Employee contract editor with a shared change/renewal form (STEP 19.14.2)."""
import tkinter as tk
from tkinter import ttk

from app.gui.components import button, checkbutton, combobox, entry, label, panel, set_invalid
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.dialogs import confirm_save
from app.gui.components.variable_calendar import VariableCalendar, friendly_duration
from app.gui.components.weekly_schedule_editor import WeeklyScheduleEditor, CLOCK_KEYS
from app.gui.components.schedule_preview import SchedulePreviewDialog
from app.gui.variable_schedule_draft import valid_period
from app.gui.components.table import DataTable, TableColumn
from app.gui.employment_term_policy import (
    LAST_FINITE_DAY, STATUS_LABELS, end_label, period_status,
    REVISION_OPTIONS, PeriodDraft, initial_period_draft,
    prepare_term, start_label, wage_label, SCHEDULE_LABELS, WEEKDAYS,
    duration_label, condition_label, weekly_label, daily_label, parse_days, parse_duration,
    PRESERVE_UNCONFIRMED, initial_condition_values, schedule_options, existing_weekly_summary,
    unconfirmed_hint, weekday_ranges,
)
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS, NOTE_INK, BLUE, INK
from app.infrastructure.system_clock import today_kst
from app.models.contract_schedule import clock_label, weekday_label
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.models.auth import AuthError
from app.models.employment_term import (
    EmploymentTermError, EmploymentTermUnavailable, EmploymentTermConflict,
    EmploymentTermValidationError,
)
from app.services.employment_term_policy import validate_employee_period

PAGE_LIMIT = 50
COLUMNS = (
    TableColumn("start", "계약 시작일", 118, 98),
    TableColumn("end", "계약 마지막 날", 130, 100),
    TableColumn("kind", "계약 유형", 135, 90),
    TableColumn("wage", "계약 시급", 125, 80, anchor="e"),
    TableColumn("status", "적용 상태", 105, 80),
)
CONDITIONS_COLUMNS = (
    *COLUMNS[:4],
    TableColumn("schedule", "근무 유형", 100, 80),
    TableColumn("weekly", "주 소정시간 / 일수·요일", 245, 145),
    TableColumn("daily", "일 순근무 / 휴게", 155, 100),
    COLUMNS[-1],
    TableColumn("weekday_times", "요일별 근무 / 휴게", 440, 170),
)
MODE_LABELS = {
    "new": "신규 근로계약",
    "correct": "계약 정보 정정",
    "change": "시급·근무조건 변경 (새 조건 등록)",
    "renew": "근로계약 갱신",
}


class EmploymentTermForm(tk.Frame):
    """Ephemeral fields, no DB/session ownership. The parent manages saves."""

    def __init__(self, parent, theme, *, employee, mode, original, save, cancel, before_calendar, supports_conditions=False, supports_schedule_details=False, supports_variable_schedule=False, supports_weekday_templates=False):
        super().__init__(parent, bg=WHITE, highlightthickness=1, highlightbackground="#DCE3ED")
        self.mode, self.original, self.employee = mode, original, employee
        self.saving = False
        self.supports_conditions = supports_conditions
        self.supports_schedule_details = supports_schedule_details
        self.supports_variable_schedule = supports_variable_schedule
        self.supports_weekday_templates = supports_weekday_templates
        self.weekly_editor = None
        self.variable_calendar = None
        self._calendar_traces = []
        self._combined = supports_conditions and mode in REVISION_OPTIONS
        self._period_drafts = {}
        self.revision_choice = self.revision_box = None
        self.condition_values = {}
        self.pickers = []
        self.fields = {}
        self.columnconfigure(0, weight=1)

        title = "계약 변경·갱신" if self._combined else MODE_LABELS[mode]
        label(self, theme, title, font="section", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=14, pady=(14,5))
        meta = tk.Frame(self, bg=WHITE)
        meta.grid(row=1, column=0, sticky="ew", padx=14, pady=(0,8))
        meta.columnconfigure(1, weight=1)
        label(meta, theme, f"{employee.name} · {employee.employee_code}", bg=WHITE, fg=MUTED).grid(
            row=0, column=0, columnspan=2, sticky="w")
        if self._combined:
            label(meta, theme, f"기존 계약: {start_label(original.effective_from)} ~ {end_label(original.effective_to)}",
                  bg=WHITE, fg=MUTED, font="small").grid(row=1, column=0, columnspan=2, sticky="w", pady=(2,4))
            label(meta, theme, "변경 유형", bg=WHITE).grid(row=2, column=0, sticky="w", padx=(0,12))
            self.revision_choice = tk.StringVar(self, value=REVISION_OPTIONS[mode])
            self.revision_box = combobox(meta, theme, values=tuple(REVISION_OPTIONS.values()),
                                         textvariable=self.revision_choice, width=25)
            self.revision_box.grid(row=2, column=1, sticky="ew")
            self.revision_box.bind("<<ComboboxSelected>>", self._on_revision_selected)
        if supports_conditions:
            self.rowconfigure(2, weight=1)
            scroll = tk.Frame(self, bg=WHITE)
            scroll.grid(row=2, column=0, sticky="nsew", padx=14)
            scroll.columnconfigure(0, weight=1)
            scroll.rowconfigure(0, weight=1)
            canvas = tk.Canvas(scroll, bg=WHITE, highlightthickness=0, height=300)
            bar = ttk.Scrollbar(scroll, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=bar.set)
            canvas.grid(row=0, column=0, sticky="nsew")
            bar.grid(row=0, column=1, sticky="ns")
            body = tk.Frame(canvas, bg=WHITE)
            window = canvas.create_window(0, 0, window=body, anchor="nw")
            body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
            self._scroll_canvas = canvas
        else:
            body = tk.Frame(self, bg=WHITE)
            body.grid(row=2, column=0, sticky="ew", padx=14)
        body.columnconfigure(1, weight=1)
        today = today_kst().isoformat()
        if employee.resigned_on is not None and today > employee.resigned_on:
            today = employee.hired_on
        draft = initial_period_draft(mode, original=original, default_start=max(today, employee.hired_on))
        self.values = {
            "hourly_wage_krw": tk.StringVar(self, value=str(original.hourly_wage_krw) if original else ""),
            "effective_from": tk.StringVar(self, value=draft.start),
            "effective_to": tk.StringVar(self, value=draft.last_day),
        }
        self.indefinite = tk.BooleanVar(self, value=draft.indefinite)

        label(body, theme, "계약 시급 (원) *", bg=WHITE).grid(row=0, column=0, sticky="w", padx=(0,12), pady=5)
        wage = entry(body, theme, textvariable=self.values["hourly_wage_krw"], width=18)
        wage.grid(row=0, column=1, sticky="ew", pady=5)
        self.fields["hourly_wage_krw"] = wage
        label(body, theme, "숫자만 입력 · 최저시급 비교는 후속 개발", font="small", fg=MUTED, bg=WHITE).grid(
            row=1, column=1, sticky="w")
        self.start_label = label(body, theme, self._start_caption(), bg=WHITE)
        self.start_label.grid(row=2, column=0, sticky="w", padx=(0,12), pady=5)
        self.start_picker = DatePicker(body, theme, self.values["effective_from"],
                                      title=self._start_caption().removesuffix(" *") + " 선택",
                                      before_open=before_calendar, max_date=lambda:MAX_DATE)
        self.start_picker.grid(row=2,column=1,sticky="ew",pady=5)
        self.pickers.append(self.start_picker)
        self.fields["effective_from"] = self.start_picker.field
        label(body, theme, "계약 마지막 날", bg=WHITE).grid(row=3,column=0,sticky="w",padx=(0,12),pady=5)
        self.end_picker = DatePicker(body, theme, self.values["effective_to"], title="계약 마지막 날 선택",
                                    before_open=before_calendar, max_date=lambda:LAST_FINITE_DAY)
        self.end_picker.grid(row=3,column=1,sticky="ew",pady=5)
        self.pickers.append(self.end_picker)
        self.fields["effective_to"] = self.end_picker.field
        self.indefinite_box = checkbutton(body, "기간의 정함 없음", variable=self.indefinite,
                                         command=self.sync_end_state)
        self.indefinite_box.grid(row=4,column=1,sticky="w",pady=(0,4))
        self.sync_end_state()
        if supports_conditions:
            if supports_schedule_details:
                self._build_schedule_conditions(body, theme, original)
            else:
                self._build_conditions(body, theme, original)
            self._bind_scroll(body)
        self.note = label(self, theme, self._hint(), font="small", fg=NOTE_INK, bg=WHITE, wraplength=460)
        self.note.grid(row=3,column=0,sticky="ew",padx=14,pady=(8,2))
        self.note.bind("<Configure>",lambda e:self.note.configure(wraplength=max(100,e.width-2)))
        self.error = label(self, theme, "", font="small", fg=DANGER, bg=WHITE, wraplength=460)
        self.error.grid(row=4,column=0,sticky="ew",padx=14,pady=(0,4))
        self.error.bind("<Configure>",lambda e:self.error.configure(wraplength=max(100,e.width-2)))
        actions = tk.Frame(self,bg=WHITE)
        actions.grid(row=5,column=0,sticky="ew",padx=14,pady=(4,12))
        self.save_button = button(actions,"저장",save)
        self.save_button.pack(side="right")
        self.cancel_button = button(actions,"취소",cancel,variant="secondary")
        self.cancel_button.pack(side="right",padx=(0,8))

    def _start_caption(self):
        return "조건 적용일 *" if self.mode == "change" else "계약 시작일 *"

    def _hint(self):
        mode = self.mode
        if self.supports_conditions:
            return {
                "new": "실제 계약상 근무조건을 등록하세요.",
                "correct": "오입력 정정 전용입니다. 실제 변경은 [계약 변경·갱신]을 사용하세요.",
                "change": "기존 계약의 마지막 날을 유지하고 적용일부터 새 조건을 등록합니다.",
                "renew": "가장 최근 계약을 기준으로 새 계약 기간을 등록합니다. 기존 계약 이력은 보존됩니다.",
            }[mode]
        if mode == "new":
            return "근무 유형은 임시 변동근무로 저장합니다. 실제 근무 유형·소정근로시간은 후속 설정에서 확정해야 합니다."
        if mode == "correct":
            return "오입력 정정 전용입니다. 실제 시급이 변경되는 경우에는 시급 변경 기능을 사용하세요."
        return f"기존 시급: {wage_label(self.original.hourly_wage_krw)}. 기존 계약의 마지막 날과 근무 조건은 유지됩니다."

    def _on_revision_selected(self, _event=None):
        choice = self.revision_choice.get()
        mode = next((key for key, value in REVISION_OPTIONS.items() if value == choice), None)
        return self.select_revision_mode(mode)

    def select_revision_mode(self, mode):
        """Change operation within the *same* form, with independent date drafts.

        Shared wage/condition widgets are not recreated or reset. No DB write
        occurs here; the chosen operation is dispatched only after confirmation.
        """
        if not self._combined:
            return False
        if self.saving or mode not in REVISION_OPTIONS:
            self.revision_choice.set(REVISION_OPTIONS[self.mode])
            return False
        self.revision_choice.set(REVISION_OPTIONS[mode])
        if mode == self.mode:
            return True
        self.close_calendars()
        self._period_drafts[self.mode] = PeriodDraft(
            self.values["effective_from"].get(), self.values["effective_to"].get(), self.indefinite.get())
        draft = self._period_drafts.get(mode) or initial_period_draft(mode, original=self.original)
        self.mode = mode
        self.values["effective_from"].set(draft.start)
        self.values["effective_to"].set(draft.last_day)
        self.indefinite.set(draft.indefinite)
        self.start_label.configure(text=self._start_caption())
        self.start_picker.title_text = self._start_caption().removesuffix(" *") + " 선택"
        self.sync_end_state()
        self.note.configure(text=self._hint())
        self.set_error()
        return True

    def set_saving(self, saving):
        self.saving = saving
        state = ["disabled"] if saving else ["!disabled"]
        self.save_button.state(state)
        if self.revision_box is not None:
            self.revision_box.state(state)

    def _bind_scroll(self, body):
        canvas = self._scroll_canvas
        def wheel(event):
            delta = getattr(event, "delta", 0)
            direction = -1 if delta > 0 or getattr(event, "num", None) == 4 else 1
            canvas.yview_scroll(direction * max(1, abs(delta)//120), "units")
            return "break"

        def reveal(event):
            canvas.update_idletasks()
            region = canvas.bbox("all")
            if not region or region[3] <= canvas.winfo_height():
                return
            widget = event.widget
            y = widget.winfo_rooty() - body.winfo_rooty()
            top = canvas.canvasy(0)
            bottom = top + canvas.winfo_height()
            if y < top:
                canvas.yview_moveto(max(0, y - 8) / region[3])
            elif y + widget.winfo_height() > bottom:
                canvas.yview_moveto(max(0, y + widget.winfo_height() - canvas.winfo_height() + 8) / region[3])

        def bind(widget):
            # Don't steal combobox dropdown wheel events; scrolling over plain
            # form surfaces and text entries remains local to this form.
            if not isinstance(widget, ttk.Combobox):
                for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                    widget.bind(event, wheel, add="+")
            if isinstance(widget, (ttk.Entry, ttk.Button, ttk.Checkbutton, ttk.Combobox, tk.Button)):
                widget.bind("<FocusIn>", reveal, add="+")
            for child in widget.winfo_children():
                bind(child)
        bind(canvas)

    def _build_conditions(self, body, theme, original):
        self.uniform = tk.BooleanVar(self, bool(original and original.daily_scheduled_seconds is not None))
        values = initial_condition_values(original)
        self.condition_values = {key: tk.StringVar(self, value=value) for key, value in values.items()}
        items = (
            ("schedule_type", "근무 유형 *", schedule_options(original)),
            ("weekly_contract_days", "주 소정근로일수", ("", "1","2","3","4","5","6","7")),
            ("weekly_contract_seconds", "주 순근로시간 (HH:MM)", None),
            ("daily_scheduled_seconds", "일 근무시간 (휴게 포함)", None),
            ("daily_break_seconds", "일 휴게시간 (HH:MM)", None),
            ("normal_worker_days_per_week", "통상근로자 주 근무일수", ("", "1","2","3","4","5","6","7")),
            ("week_start_weekday", "주 시작 요일", WEEKDAYS),
            ("weekly_rest_weekday", "주휴일 (미지정 가능)", ("", *WEEKDAYS)),
        )
        label(body, theme, "근로조건", font="section", bg=WHITE).grid(row=5, column=0, columnspan=2, sticky="w", pady=(10,3))
        self.schedule_hint = label(body, theme, "", font="small", fg=MUTED, bg=WHITE, wraplength=405)
        self.schedule_hint.grid(row=6, column=0, columnspan=2, sticky="ew")
        for index, (key, title, options) in enumerate(items):
            row = 7 + index + (1 if index >= 2 else 0)
            label(body, theme, title, bg=WHITE).grid(row=row, column=0, sticky="w", pady=4, padx=(0,12))
            widget = (entry(body, theme, textvariable=self.condition_values[key], width=15) if options is None
                      else combobox(body, theme, values=options, textvariable=self.condition_values[key], width=15))
            widget.grid(row=row, column=1, sticky="ew", pady=4)
            self.fields[key] = widget
        self.uniform_box = checkbutton(body, "매 근무일 동일 시간·휴게 적용 (주 순근로시간 자동 계산)",
                                       variable=self.uniform, command=self._sync_conditions)
        self.uniform_box.grid(row=9, column=0, columnspan=2, sticky="w")
        for key in ("schedule_type", "weekly_contract_days", "daily_scheduled_seconds", "daily_break_seconds"):
            self.condition_values[key].trace_add("write", self._sync_conditions)
        self._sync_conditions()

    def _sync_conditions(self, *_):
        preserve = self.condition_values["schedule_type"].get() == PRESERVE_UNCONFIRMED
        for key in self.condition_values:
            if key != "schedule_type":
                self.fields[key].state(["disabled" if preserve else "!disabled"])
        self.uniform_box.state(["disabled" if preserve else "!disabled"])
        if preserve:
            self.schedule_hint.configure(text=unconfirmed_hint(self.original))
            return
        uniform = self.uniform.get()
        for key in ("daily_scheduled_seconds", "daily_break_seconds"):
            self.fields[key].state(["!disabled" if uniform else "disabled"])
        self.fields["weekly_contract_seconds"].state(["disabled" if uniform else "!disabled"])
        values = self.condition_values
        self.schedule_hint.configure(text=(
            "고정근무: STEP 22 반복 패턴 적용 대상" if values["schedule_type"].get() == "고정근무"
            else "변동근무: 날짜별 일정 관리 · 주 시간/일수 미정 시 산정 보류" if values["schedule_type"].get() == "변동근무"
            else "근무 유형을 선택하세요."))
        if uniform:
            try:
                days = parse_days(values["weekly_contract_days"].get(), "weekly_contract_days")
                gross = parse_duration(values["daily_scheduled_seconds"].get(), "daily_scheduled_seconds")
                breaks = parse_duration(values["daily_break_seconds"].get(), "daily_break_seconds")
                result = duration_label((gross-breaks)*days) if days is not None and gross > breaks else ""
            except EmploymentTermValidationError:
                result = ""
            values["weekly_contract_seconds"].set(result)


    def _build_schedule_conditions(self, body, theme, original):
        """Detailed fixed pattern; variable and legacy contracts keep their own summary input."""
        mask = getattr(original, "work_weekday_mask", None)
        templates = getattr(original, "weekday_templates", ())
        if templates:
            mask = sum(1 << t.weekday for t in templates)
        self._legacy_fixed = bool(original and original.schedule_type == "FIXED" and mask is None)
        self._legacy_details = tk.BooleanVar(self, value=not self._legacy_fixed)
        self.uniform = tk.BooleanVar(self, bool(original and original.daily_scheduled_seconds is not None))
        values = initial_condition_values(original, details=True)
        self.condition_values = {k: tk.StringVar(self, value=v) for k, v in values.items()}
        self.weekday_vars = [tk.BooleanVar(self, value=bool((mask or 0) & (1 << i))) for i in range(7)]

        section = tk.Frame(body, bg=WHITE)
        section.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(12, 4))
        section.columnconfigure(1, weight=1)
        label(section, theme, "근로조건 설정", font="section", bg=WHITE).grid(row=0, column=0, columnspan=2, sticky="w")
        label(section, theme, "근무 유형 *", bg=WHITE).grid(row=1, column=0, sticky="w", padx=(0, 12), pady=5)
        self.fields["schedule_type"] = combobox(section, theme, values=schedule_options(original),
                                                textvariable=self.condition_values["schedule_type"])
        self.fields["schedule_type"].grid(row=1, column=1, sticky="ew", pady=5)
        self.schedule_hint = label(section, theme, "", font="small", fg=MUTED, bg=WHITE, wraplength=425)
        self.schedule_hint.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.schedule_hint.bind("<Configure>", lambda e: self.schedule_hint.configure(wraplength=max(120, e.width-2)))
        self.legacy_box = checkbutton(section, "기존 계약에 정상 근무 요일·시각 등록",
                                      variable=self._legacy_details)
        self.legacy_box.grid(row=3, column=0, columnspan=2, sticky="w")

        self.fixed_panel = panel(section)
        self.fixed_panel.grid(row=4, column=0, columnspan=2, sticky="ew", pady=4)
        self.fixed_panel.columnconfigure(0, weight=1)
        label(self.fixed_panel, theme, "정상 근무 요일", font="body", fg=MUTED, bg=WHITE).grid(row=0,column=0,sticky="w",padx=10,pady=(10,4))
        weekdays = tk.Frame(self.fixed_panel, bg=WHITE)
        weekdays.grid(row=1, column=0, sticky="ew", padx=10)
        self.weekday_boxes = []
        for i, name in enumerate(WEEKDAYS):
            weekdays.columnconfigure(i,weight=1,uniform="weekdays")
            w = ttk.Button(weekdays, text=name+"\n□", width=3, style="Admin.WeekdayOff.TButton",
                           command=lambda i=i:self.weekday_vars[i].set(not self.weekday_vars[i].get()))
            w.grid(row=0,column=i,sticky="ew",padx=2)
            self.weekday_boxes.append(w)
        self.fields["work_weekday_mask"] = self.weekday_boxes[0]
        self.day_summary = label(self.fixed_panel, theme, "", fg=BLUE, font="body", bg=WHITE)
        self.day_summary.grid(row=2,column=0,sticky="w",padx=10,pady=(4,8))

        self.separate_times = tk.BooleanVar(self, value=bool(templates))
        if self.supports_weekday_templates:
            self.separate_box=checkbutton(self.fixed_panel,"요일별 시간 다르게",variable=self.separate_times,
                                         command=self._sync_schedule_conditions)
            self.separate_box.grid(row=9,column=0,sticky="w",padx=10,pady=4)
            self.weekly_editor=WeeklyScheduleEditor(self.fixed_panel,theme,weekday_vars=self.weekday_vars,original=templates)
            self.weekly_editor.grid(row=10,column=0,sticky="ew",padx=10,pady=(0,8))
            if templates and len({tuple(getattr(t,k) for k in CLOCK_KEYS) for t in templates})==1:
                for k in CLOCK_KEYS:
                    self.condition_values[k].set(clock_label(getattr(templates[0],k),annotate=False))
        clocks = self.common_clocks = tk.Frame(self.fixed_panel,bg=WHITE)
        clocks.grid(row=3,column=0,sticky="ew",padx=10)
        clocks.columnconfigure(0,weight=1,uniform="clock")
        clocks.columnconfigure(2,weight=1,uniform="clock")
        for row, title, left, right in (
            (0, "근무 시간 * (HH:MM)", "work_start_minute", "work_end_minute"),
            (2, "일 휴게 구간 (HH:MM)", "break_start_minute", "break_end_minute"),
        ):
            label(clocks, theme, title, font="small",fg=MUTED,bg=WHITE).grid(row=row,column=0,columnspan=3,sticky="w",pady=(5,2))
            label(clocks, theme, "~", fg=MUTED,bg=WHITE).grid(row=row+1,column=1,padx=4)
            for col, key in ((0,left),(2,right)):
                self.fields[key] = entry(clocks,theme,textvariable=self.condition_values[key],width=8)
                self.fields[key].grid(row=row+1,column=col,sticky="ew",pady=3)
        label(self.fixed_panel,theme,"휴게 없음: 두 칸을 모두 비워두세요. 종료 시각이 이르면 익일로 계산합니다.",
              font="small",fg=MUTED,bg=WHITE,wraplength=420).grid(row=8,column=0,sticky="w",padx=10,pady=4)
        self.clock_summary = label(self.fixed_panel,theme,"",font="small",fg=BLUE,bg=WHITE,wraplength=420)
        self.clock_summary.grid(row=5,column=0,sticky="w",padx=10,pady=(0,5))
        totals = self.common_totals = tk.Frame(self.fixed_panel,bg=WHITE)
        totals.grid(row=6,column=0,sticky="ew",padx=10,pady=(2,10))
        totals.columnconfigure(0,weight=1,uniform="totals")
        totals.columnconfigure(1,weight=1,uniform="totals")
        self.common_separator=ttk.Separator(self.fixed_panel,orient="horizontal")
        self.common_separator.grid(row=4,column=0,sticky="ew",padx=10)
        self.calculated = {}
        for i, (key, caption) in enumerate((
            ("daily_scheduled_seconds","일 근무시간 (휴게 포함)"),
            ("daily_break_seconds","일 휴게시간"),
            ("daily_net_seconds","일 순근로시간"),
            ("weekly_contract_seconds","주 순근로시간"),
        )):
            row,col=divmod(i,2)
            label(totals,theme,caption,font="small",bg=WHITE,fg=MUTED).grid(row=row*2,column=col,sticky="w",pady=(5,2),padx=(0,8))
            widget=label(totals,theme,"—",font="section",fg=SUCCESS if i>=2 else INK,bg=WHITE)
            widget.grid(row=row*2+1,column=col,sticky="w",pady=(0,5))
            self.calculated[key]=widget
        self.schedule_error = label(self.fixed_panel,theme,"",font="small",fg=DANGER,bg=WHITE,wraplength=420)
        self.schedule_error.grid(row=7,column=0,sticky="ew",padx=10,pady=(0,6))
        if self.weekly_editor is not None:
            self.separate_box.grid_configure(row=3)
            self.common_clocks.grid_configure(row=4)
            self.common_separator.grid_configure(row=5)
            self.clock_summary.grid_configure(row=6)
            self.common_totals.grid_configure(row=7)
            self.schedule_error.grid_configure(row=8)
            # The common hint stays at row 8 as constructed; move it below the
            # clock error and the editor itself so they never occupy one cell.
            for widget in self.fixed_panel.grid_slaves(row=8):
                if widget is not self.schedule_error:
                    widget.grid_configure(row=10)
            self.weekly_editor.grid_configure(row=4)

        if self.supports_variable_schedule:
            self.variable_calendar = VariableCalendar(section,theme,
                original_shifts=original.variable_shifts if original else (),
                period=self._variable_period,mode=lambda:self.mode)
            self.variable_calendar.grid(row=4,column=0,columnspan=2,sticky="ew",pady=4)
            self.variable_summary_enabled = tk.BooleanVar(self,
                value=existing_weekly_summary(original))
            self.variable_summary_box = checkbutton(section,"계약상 주 소정근로시간·일수 별도 입력 (선택)",
                                                    variable=self.variable_summary_enabled,command=self._sync_schedule_conditions)
            self.variable_summary_box.grid(row=5,column=0,columnspan=2,sticky="w",pady=2)
            for v in (self.values["effective_from"],self.values["effective_to"],self.indefinite):
                name=v.trace_add("write",lambda *_:self.variable_calendar.period_changed())
                self._calendar_traces.append((v,name))
        self.summary_panel = panel(section)
        self.summary_panel.grid(row=6,column=0,columnspan=2,sticky="ew",pady=4)
        self.summary_panel.columnconfigure(1,weight=1)
        self.summary_title=label(self.summary_panel,theme,"",font="section",bg=WHITE)
        self.summary_title.grid(row=0,column=0,columnspan=2,sticky="w",padx=10,pady=(10,5))
        self.summary_hint=label(self.summary_panel,theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=425)
        self.summary_hint.grid(row=1,column=0,columnspan=2,sticky="ew",padx=10)
        checkbutton(self.summary_panel,"매 근무일 동일 시간·휴게 적용 (주 시간 자동 계산)",
                    variable=self.uniform).grid(row=2,column=0,columnspan=2,sticky="w",padx=10,pady=4)
        items = (
            ("weekly_contract_days", "주 소정근로일수", ("", "1","2","3","4","5","6","7")),
            ("daily_scheduled_seconds", "일 근무시간 (휴게 포함)", None),
            ("daily_break_seconds", "일 휴게시간 (HH:MM)", None),
            ("weekly_contract_seconds", "주 순근로시간 (HH:MM)", None),
        )
        for i,(key,caption,choices) in enumerate(items,3):
            label(self.summary_panel,theme,caption,bg=WHITE).grid(row=i,column=0,sticky="w",padx=10,pady=4)
            widget = (entry(self.summary_panel,theme,textvariable=self.condition_values[key],width=12) if choices is None
                      else combobox(self.summary_panel,theme,values=choices,textvariable=self.condition_values[key],width=12))
            self.fields[key]=widget
            widget.grid(row=i,column=1,sticky="ew",padx=(0,10),pady=4)

        reference = self.reference_panel = panel(section)
        reference.grid(row=7,column=0,columnspan=2,sticky="ew",pady=(7,0))
        reference.columnconfigure(1,weight=1)
        label(reference,theme,"주간 산정 기준",font="section",bg=WHITE).grid(row=0,column=0,columnspan=2,sticky="w",padx=10,pady=(10,4))
        label(reference,theme,"통상근로자 기준은 직원 본인의 정상 근무일수와 별개입니다.",
              font="small",fg=MUTED,bg=WHITE,wraplength=425).grid(row=1,column=0,columnspan=2,sticky="w",padx=10)
        for i,(key,caption,choices) in enumerate((
            ("normal_worker_days_per_week","통상근로자 주 근무일수",("", "1","2","3","4","5","6","7")),
            ("week_start_weekday","주 시작 요일",WEEKDAYS),
            ("weekly_rest_weekday","주휴일 (미지정 가능)",("", *WEEKDAYS)),
        ),2):
            label(reference,theme,caption,bg=WHITE).grid(row=i,column=0,sticky="w",padx=10,pady=4)
            widget=combobox(reference,theme,values=choices,textvariable=self.condition_values[key],width=12)
            self.fields[key]=widget
            widget.grid(row=i,column=1,sticky="ew",padx=(0,10),pady=4)

        for key,var in self.condition_values.items():
            if key != "weekly_contract_seconds":
                var.trace_add("write",self._sync_schedule_conditions)
        for var in (*self.weekday_vars,self.uniform,self._legacy_details):
            var.trace_add("write",self._sync_schedule_conditions)
        self._sync_schedule_conditions()

    def _variable_period(self):
        return valid_period(self.values["effective_from"].get(),
                            self.values["effective_to"].get(),self.indefinite.get())

    def _weekday_mask(self):
        return sum(1 << i for i,var in enumerate(self.weekday_vars) if var.get())

    def _details_enabled(self):
        return (self.condition_values["schedule_type"].get() == "고정근무"
                and (not self._legacy_fixed or self._legacy_details.get()))

    def _sync_schedule_conditions(self, *_):
        values = self.condition_values
        schedule = values["schedule_type"].get()
        fixed = schedule == "고정근무"
        detailed = self._details_enabled()
        variable = schedule=="변동근무" and self.supports_variable_schedule
        if self.supports_variable_schedule:
            if variable:
                self.variable_calendar.grid()
                self.variable_summary_box.grid()
                self.variable_calendar.period_changed()
            else:
                self.variable_calendar.grid_remove()
                self.variable_summary_box.grid_remove()
        if schedule == PRESERVE_UNCONFIRMED:
            self.fixed_panel.grid_remove()
            self.summary_panel.grid_remove()
            self.legacy_box.grid_remove()
            self.reference_panel.grid_remove()
            self.schedule_hint.configure(text=unconfirmed_hint(self.original))
            return
        self.reference_panel.grid()
        for i,w in enumerate(self.weekday_boxes):
            chosen=self.weekday_vars[i].get()
            w.configure(text=WEEKDAYS[i]+("\n✓" if chosen else "\n□"),
                        style="Admin.WeekdayOn.TButton" if chosen else "Admin.WeekdayOff.TButton")
        self.schedule_hint.configure(text=(
            "고정근무: 매주 같은 요일과 근무·휴게 시각을 적용합니다." if fixed else
            ("변동근무: 날짜별 근무·휴게 시각을 달력에서 지정합니다." if variable else
             "변동근무: 날짜별 달력 저장에는 v7 DB 업데이트가 필요합니다.")
            if schedule == "변동근무" else "근무 유형을 선택하세요."))
        if fixed and self._legacy_fixed:
            self.legacy_box.grid()
        else:
            self.legacy_box.grid_remove()
        if detailed:
            self.summary_panel.grid_remove()
            self.fixed_panel.grid()
            mask = self._weekday_mask()
            self.day_summary.configure(text="주 " + weekday_label(mask) if mask else "정상 근무 요일을 선택하세요.")
            if self.__dict__.get("weekly_editor") is not None:
                separate=self.separate_times.get()
                for widget in (self.common_clocks,self.common_totals,self.common_separator,self.clock_summary,self.schedule_error):
                    widget.grid_remove() if separate else widget.grid()
                self.weekly_editor.grid() if separate else self.weekly_editor.grid_remove()
                self.weekly_editor.sync(separate, tuple(values[k].get() for k in CLOCK_KEYS))
                if separate:
                    return
            try:
                data = parse_fixed_schedule(mask, *(values[k].get() for k in (
                    "work_start_minute","work_end_minute","break_start_minute","break_end_minute")))
            except EmploymentTermValidationError as exc:
                for widget in self.calculated.values():
                    widget.configure(text="—")
                self.schedule_error.configure(text=str(exc))
                self.clock_summary.configure(text="")
                return
            for key,widget in self.calculated.items():
                value = (data["daily_scheduled_seconds"] - data["daily_break_seconds"]
                         if key == "daily_net_seconds" else data[key])
                widget.configure(text=friendly_duration(value))
            work = "근무 " + clock_label(data["work_start_minute"]) + " ~ " + clock_label(data["work_end_minute"])
            rest = ("휴게 없음" if data["break_start_minute"] is None else
                    "휴게 " + clock_label(data["break_start_minute"]) + " ~ " + clock_label(data["break_end_minute"]))
            self.clock_summary.configure(text=(work + "  /  " + rest) if data["work_end_minute"] >= 1440 else "")
            self.schedule_error.configure(text="")
        else:
            self.fixed_panel.grid_remove()
            if variable and not self.variable_summary_enabled.get():
                self.summary_panel.grid_remove()
                return
            self.summary_panel.grid()
            self.summary_title.configure(text="기존 고정근무 요약" if fixed else "변동근무 · 계약 기준")
            self.summary_hint.configure(text=(
                "기존 v5 계약에 요일·시각 정보가 없습니다. 필요하면 위 체크박스를 선택하여 등록하세요." if fixed else
                "달력의 월간 예정시간과 계약상 주 소정근로시간은 별개입니다. 미정이라면 두 항목을 비워둘 수 있습니다."))
            uniform = self.uniform.get()
            for key in ("daily_scheduled_seconds","daily_break_seconds"):
                self.fields[key].state(["!disabled" if uniform else "disabled"])
            self.fields["weekly_contract_seconds"].state(["disabled" if uniform else "!disabled"])
            if uniform:
                try:
                    days = parse_days(values["weekly_contract_days"].get(),"weekly_contract_days")
                    gross = parse_duration(values["daily_scheduled_seconds"].get(),"daily_scheduled_seconds")
                    breaks = parse_duration(values["daily_break_seconds"].get(),"daily_break_seconds")
                    result = duration_label((gross-breaks)*days) if days is not None and gross > breaks else ""
                except EmploymentTermValidationError:
                    result = ""
                values["weekly_contract_seconds"].set(result)

    def sync_end_state(self):
        fixed = self.mode == "change"
        if fixed:
            original_period = initial_period_draft("change", original=self.original)
            self.values["effective_to"].set(original_period.last_day)
            self.indefinite.set(original_period.indefinite)
        self.indefinite_box.state(["disabled"] if fixed else ["!disabled"])
        disabled = fixed or self.indefinite.get()
        if disabled:
            self.end_picker.close()
        if self.indefinite.get() and not fixed:
            self.values["effective_to"].set("")
        state = ["disabled"] if disabled else ["!disabled"]
        self.end_picker.field.state(state)
        self.end_picker.arrow.state(state)

    def calendar_allowed(self, picker):
        return picker in self.pickers and not (
            picker is self.end_picker and (self.mode == "change" or self.indefinite.get()))

    def data(self):
        if self._combined and self.revision_choice.get() != REVISION_OPTIONS[self.mode]:
            raise EmploymentTermValidationError("term", "변경 유형을 다시 선택하세요.")
        conditions = None
        if self.supports_conditions:
            conditions = {**{k: v.get() for k, v in self.condition_values.items()},
                          "uniform": self.uniform.get()}
            if self.supports_schedule_details:
                conditions.update(schedule_details=self._details_enabled(), work_weekday_mask=self._weekday_mask())
                if (self.__dict__.get("weekly_editor") is not None and self._details_enabled() and self.separate_times.get()):
                    conditions["weekday_templates"]=self.weekly_editor.collect()
        shifts=None
        if self.supports_variable_schedule:
            if conditions["schedule_type"]=="변동근무":
                shifts=self.variable_calendar.collect()
                if not self.variable_summary_enabled.get():
                    conditions.update(uniform=False,weekly_contract_days="",weekly_contract_seconds="")
            else:
                shifts=()
        return prepare_term(self.mode, original=self.original,
                            wage=self.values["hourly_wage_krw"].get(),
                            start=self.values["effective_from"].get(),
                            last_day=self.values["effective_to"].get(),
                            indefinite=self.indefinite.get(),
                            conditions=conditions, variable_shifts=shifts)

    def set_error(self, message="", field=None):
        self.error.configure(text=message)
        for key, widget in self.fields.items():
            set_invalid(widget, key == field)
        if field in self.fields and not self.fields[field].instate(["disabled"]):
            if self.fields[field].winfo_ismapped():
                self.fields[field].focus_set()

    def close_calendars(self):
        for picker in self.pickers:
            picker.close()

    def destroy(self):
        self.close_calendars()
        self.original = self.employee = None
        self._period_drafts.clear()
        if self.revision_choice is not None:
            self.revision_choice.set("")
        for var,name in self._calendar_traces:
            var.trace_remove("write",name)
        self._calendar_traces.clear()
        for var in self.values.values():
            var.set("")
        # Condition traces refer to live widgets; destroying them releases form state.
        for var in self.condition_values.values():
            for mode, name in var.trace_info():
                var.trace_remove(mode, name)
            var.set("")
        if self.supports_schedule_details:
            for var in (*self.weekday_vars, self.uniform, self._legacy_details):
                for mode, name in var.trace_info():
                    var.trace_remove(mode, name)
        self.condition_values.clear()
        super().destroy()


class EmploymentTermsPanel(tk.Frame):
    """A disposable detail view inside Employee management, not a new route."""
    def __init__(self, parent, theme, *, employee_id, operation, authorize, on_back, on_auth_failed,
                 detail=False, on_edit=None, on_audit=None, on_cards=None, on_attendance=None, on_calendar=None):
        super().__init__(parent,bg=BG)
        self.theme, self.employee_id = theme, employee_id
        self.operation, self.authorize = operation, authorize
        self.on_back, self.on_auth_failed = on_back, on_auth_failed
        self.detail_mode = detail
        self.edit_employee_button = self.employee_audit_button = None
        self._closed = False
        self._overview = None
        self._rows = {}
        self._offset = self._total = 0
        self.form = None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(0,weight=1)
        self.list_panel = tk.Frame(self,bg=BG)
        self.list_panel.grid(row=0,column=0,sticky="nsew")
        self.list_panel.columnconfigure(0,weight=1)
        self.list_panel.rowconfigure(3,weight=1)
        heading=panel(self.list_panel)
        heading.grid(row=0,column=0,sticky="ew")
        heading.columnconfigure(0,weight=1)
        self.title_label=label(heading,theme,"근로계약 관리",font="section",bg=WHITE)
        self.title_label.grid(row=0,column=0,sticky="ew",padx=10,pady=8)
        self.back_button=button(heading,"직원 목록",self.back,variant="secondary")
        self.back_button.grid(row=0,column=1,sticky="e",padx=10,pady=8)
        if detail:
            if on_edit is not None:
                self.edit_employee_button = button(heading, "기본 정보 수정", on_edit, variant="secondary")
                self.edit_employee_button.grid(row=0,column=2,padx=(0,5),pady=8)
            if on_audit is not None:
                self.employee_audit_button = button(heading, "직원 감사 로그", on_audit, variant="secondary")
                self.employee_audit_button.grid(row=0,column=3,padx=(0,10),pady=8)

        if detail and on_cards is not None:
            self.employee_cards_button=button(heading,"RFID 카드 관리",on_cards,variant="secondary")
            self.employee_cards_button.grid(row=0,column=4,padx=(0,10),pady=8)

        summary=panel(self.list_panel)
        summary.grid(row=1,column=0,sticky="ew",pady=(8,5))
        summary.columnconfigure(0,weight=1)
        self.summary=label(summary,theme,"",font="section",bg=WHITE,wraplength=440)
        self.summary.grid(row=0,column=0,sticky="ew",padx=10,pady=(8,3))
        self.summary.bind("<Configure>",lambda e:self.summary.configure(wraplength=max(100,e.width-2)))
        self.summary_detail=label(summary,theme,"",font="small",bg=WHITE,fg=MUTED,wraplength=440)
        self.summary_detail.grid(row=1,column=0,sticky="ew",padx=10,pady=(0,8))
        self.summary_detail.bind("<Configure>",lambda e:self.summary_detail.configure(wraplength=max(100,e.width-2)))
        if detail:
            self.employee_info = label(summary,theme,"",font="body",bg=WHITE,wraplength=440)
            self.employee_info.grid(row=2,column=0,sticky="ew",padx=10,pady=(0,8))
            self.employee_info.bind("<Configure>",lambda e:self.employee_info.configure(wraplength=max(100,e.width-2)))
            if on_attendance is not None:
                self.employee_attendance_button=button(summary,"출퇴근 기록",on_attendance,variant="secondary")
                self.employee_attendance_button.grid(row=2,column=1,sticky="e",padx=(0,10),pady=(0,8))
            if on_calendar is not None:
                self.employee_calendar_button=button(summary,"직원 상세 달력",on_calendar,variant="secondary")
                self.employee_calendar_button.grid(row=2,column=2,sticky="e",padx=(0,10),pady=(0,8))


        actions=tk.Frame(self.list_panel,bg=BG)
        actions.grid(row=2,column=0,sticky="ew",pady=(3,6))
        self.new_button=button(actions,"신규 계약",self.open_new)
        self.new_button.grid(row=0,column=0,sticky="w")
        self.correct_button=button(actions,"정보 정정",self.open_correct,variant="secondary")
        self.correct_button.grid(row=0,column=1,padx=5)
        self.change_button=button(actions,"시급 변경",self.open_change_or_renew,variant="secondary")
        self.change_button.grid(row=0,column=2)
        actions.columnconfigure(3,weight=1)
        self.refresh_button=button(actions,"새로고침",self.refresh,variant="secondary")
        self.refresh_button.grid(row=0,column=4,sticky="e")

        self.table=DataTable(self.list_panel,CONDITIONS_COLUMNS,height=5)
        self.table.tree.configure(displaycolumns=tuple(c.key for c in COLUMNS))
        self.table.grid(row=3,column=0,sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._selection_changed(),add="+")
        for state,color in (("current",SUCCESS),("future",BLUE),("expired",MUTED),
                            ("resigned",MUTED),("review",DANGER)):
            self.table.tree.tag_configure(state,foreground=color)
        footer=tk.Frame(self.list_panel,bg=BG)
        footer.grid(row=4,column=0,sticky="ew",pady=(6,0))
        footer.columnconfigure(0,weight=1)
        self.message=label(footer,theme,"",font="small",fg=MUTED,wraplength=340)
        self.message.grid(row=0,column=0,sticky="ew")
        self.message.bind("<Configure>",lambda e:self.message.configure(wraplength=max(100,e.width-2)))
        self.prev_button=button(footer,"이전",lambda:self.turn_page(-1),variant="secondary")
        self.prev_button.grid(row=0,column=1,padx=4)
        self.next_button=button(footer,"다음",lambda:self.turn_page(1),variant="secondary")
        self.next_button.grid(row=0,column=2)
        self.selected_schedule=label(footer,theme,"",font="small",fg=MUTED,wraplength=400)
        self.selected_schedule.grid(row=1,column=0,columnspan=3,sticky="ew",pady=(4,0))
        self.selected_schedule.bind("<Configure>",lambda e:self.selected_schedule.configure(wraplength=max(100,e.width-4)))
        self._buttons()

    def _selection_changed(self):
        self._buttons()
        t=self._selected()
        if t is not None and t.weekday_templates:
            work,rest=weekday_ranges(t)
            self.selected_schedule.configure(text=f"선택 계약 · 근무 {work}\n휴게 {rest}")
        else:
            self.selected_schedule.configure(text="")

    def _buttons(self):
        if self._closed:
            return
        ready=self._overview is not None and self.form is None
        selected=bool(ready and self._selected())
        extended=bool(ready and self._overview.supports_conditions)
        self.change_button.configure(text="계약 변경·갱신" if extended else "시급 변경")
        for widget in (getattr(self, "edit_employee_button", None), getattr(self, "employee_audit_button", None), self.__dict__.get("employee_cards_button"), self.__dict__.get("employee_attendance_button"), self.__dict__.get("employee_calendar_button")):
            if widget is not None:
                widget.state(["!disabled" if ready else "disabled"])
        for widget,enabled in ((self.new_button,ready),(self.correct_button,selected),
                (self.change_button,selected),(self.refresh_button,self.form is None),
                (self.prev_button,ready and self._offset>0),
                (self.next_button,ready and self._offset+PAGE_LIMIT<self._total)):
            widget.state(["!disabled" if enabled else "disabled"])

    def _selected(self):
        ids=self.table.selected_ids()
        return self._rows.get(ids[0]) if ids else None

    def _message(self,text,color=MUTED):
        if not self._closed:
            self.message.configure(text=text,fg=color)

    def _clear(self):
        self._overview=None
        self._rows.clear()
        self._offset=self._total=0
        self.title_label.configure(text="직원 상세" if getattr(self,"detail_mode",False) else "근로계약 관리")
        if getattr(self,"detail_mode",False):
            self.employee_info.configure(text="")
        self.summary.configure(text="",fg=MUTED)
        self.summary_detail.configure(text="")
        self.table.set_rows(())
        if self.__dict__.get("selected_schedule") is not None:
            self.selected_schedule.configure(text="")
        self._buttons()

    def _auth_failed(self):
        if not self._closed:
            self.on_auth_failed()

    def refresh(self, *, selected=None):
        return self._load(0,selected=selected)

    def turn_page(self,direction):
        if direction not in (-1,1):
            return False
        offset=self._offset+direction*PAGE_LIMIT
        if not 0<=offset<self._total:
            return False
        return self._load(offset)

    def _load(self,offset,*,selected=None):
        if self._closed or self.form is not None:
            return False
        self._clear()
        try:
            self.authorize()
            view=self.operation("overview",self.employee_id,limit=PAGE_LIMIT,offset=offset)
            if offset and not view.history.items:
                view=self.operation("overview",self.employee_id,limit=PAGE_LIMIT,offset=0)
            if view.employee.employee_id!=self.employee_id:
                raise EmploymentTermUnavailable("직원 계약 조회 결과를 확인할 수 없습니다.")
        except AuthError:
            self._auth_failed()
            return False
        except EmploymentTermError as exc:
            self._message(str(exc),DANGER)
            return False
        except Exception:
            self._message("근로계약을 조회할 수 없습니다. 다시 시도하세요.",DANGER)
            return False
        if self._closed:
            return False
        self._overview=view
        self.table.tree.configure(displaycolumns=tuple(c.key for c in (
            (CONDITIONS_COLUMNS if getattr(view,"supports_weekday_templates",False) else CONDITIONS_COLUMNS[:-1]) if view.supports_conditions else COLUMNS)))
        self._offset,self._total=view.history.offset,view.history.total
        self._rows={t.term_id:t for t in view.history.items}
        title = "직원 상세" if getattr(self,"detail_mode",False) else "근로계약 관리"
        self.title_label.configure(text=f"{title} · {view.employee.name} ({view.employee.employee_code})")
        if getattr(self,"detail_mode",False):
            from app.models.employee import WORKPLACES
            from app.gui.employee_roster import STATUSES
            e = view.employee
            self.employee_info.configure(text=(
                f"전화번호: {e.phone or '미등록'}    직책: {e.position or '미등록'}    "
                f"소속 지점: {WORKPLACES.get(e.workplace_code, '미지정')}\n"
                f"재직 상태: {STATUSES.get(e.status, '확인 필요')}    입사일: {e.hired_on}    "
                f"퇴직일: {e.resigned_on or '—'}"))

        if view.current_review_required:
            self.summary.configure(text="현재 계약: 검토 필요",fg=DANGER)
            detail="중복 또는 유효하지 않은 계약 데이터로 현재 시급을 확정할 수 없습니다."
        elif view.current is None:
            self.summary.configure(text="현재 유효한 계약 없음",fg=MUTED)
            detail=f"기준일 {view.as_of} · 계약 시급 미적용"
        else:
            current=view.current
            self.summary.configure(text=f"현재 계약 시급: {wage_label(current.hourly_wage_krw)}",fg=SUCCESS)
            detail=f"{start_label(current.effective_from)} ~ {end_label(current.effective_to)} · 기준일 {view.as_of}"
            if view.supports_conditions:
                detail+=f"\n{condition_label(current)} · 주 {weekly_label(current)} · 일 {daily_label(current)}"
                if current.weekday_templates:
                    work,rest=weekday_ranges(current)
                    detail+=f"\n근무 {work}\n휴게 {rest}"
                elif current.work_weekday_mask is not None:
                    detail+=f"\n근무 {clock_label(current.work_start_minute)} ~ {clock_label(current.work_end_minute)}"
                    if current.break_start_minute is not None:
                        detail+=f" · 휴게 {clock_label(current.break_start_minute)} ~ {clock_label(current.break_end_minute)}"
        self.summary_detail.configure(text=detail)
        rows=[]
        tags={}
        for t in view.history.items:
            state=period_status(t,view.employee,view.as_of,review_required=view.current_review_required)
            rows.append((t.term_id,(start_label(t.effective_from),end_label(t.effective_to),
                                  "무기한" if t.effective_to is None else "기간제",
                                  wage_label(t.hourly_wage_krw),condition_label(t),weekly_label(t),daily_label(t),STATUS_LABELS[state],
                                  " · 휴게 ".join(weekday_ranges(t)) if t.weekday_templates else "—")))
            tags[t.term_id]=state
        self.table.set_rows(rows)
        for term_id,state in tags.items():
            self.table.tree.item(term_id,tags=(state,))
        if selected in self._rows:
            self.table.tree.selection_set(selected)
            self.table.tree.see(selected)
        self._message(f"총 {self._total}개 계약 · {self._offset//PAGE_LIMIT+1} 페이지")
        self._buttons()
        return True

    def _open_form(self,mode,original=None):
        if self._closed or self.form is not None or self._overview is None:
            return False
        if mode!="new" and original is None:
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        self.form=EmploymentTermForm(self,self.theme,employee=self._overview.employee,
                                     mode=mode,original=original,save=self.save,cancel=self.cancel,
                                     before_calendar=self._before_calendar, supports_conditions=self._overview.supports_conditions,
                                     supports_schedule_details=self._overview.supports_schedule_details,
                                     supports_variable_schedule=self._overview.supports_variable_schedule,
                                     supports_weekday_templates=getattr(self._overview,"supports_weekday_templates",False))
        self.list_panel.grid_remove()
        self.form.grid(row=0,column=0,sticky="nsew" if self._overview.supports_conditions else "new")
        self.form.fields["hourly_wage_krw"].focus_set()
        return True

    def open_new(self):
        return self._open_form("new")

    def open_correct(self):
        return self._open_form("correct",self._selected())

    def open_change_or_renew(self):
        return self._open_form("change", self._selected())

    def open_change(self):
        # Retained as a compatibility entry point for v4 and existing callers.
        return self.open_change_or_renew()

    def open_renew(self):
        # Retained for existing callers; v5 uses the same form with renewal selected.
        if self._overview is None or not self._overview.supports_conditions:
            return False
        return self._open_form("renew", self._selected())

    def _before_calendar(self,picker):
        form=self.form
        if self._closed or form is None or form.saving or not form.calendar_allowed(picker):
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        for other in form.pickers:
            if other is not picker:
                other.close()
        return True

    def _close_form(self):
        form,self.form=self.form,None
        if form is not None:
            form.destroy()
        if not self._closed:
            self.list_panel.grid()
            self._buttons()

    def cancel(self):
        if self._closed or self.form is None or self.form.saving:
            return False
        selected=self.form.original.term_id if self.form.original else None
        self._close_form()
        return self.refresh(selected=selected)

    def back(self):
        if self._closed or (self.form is not None and self.form.saving):
            return False
        self.on_back()
        return True

    def save(self):
        form=self.form
        if self._closed or form is None or form.saving:
            return False
        form.set_saving(True)
        form.close_calendars()
        try:
            self.authorize()
            form.set_error()
            data=form.data()
            validate_employee_period(form.employee,data)
            original=form.original
            mode=form.mode
            if mode=="new":
                prompt="신규 근로계약을 등록하시겠습니까?" + ("" if form.supports_conditions else "\n근무 유형은 후속 설정 전까지 임시 변동근무로 저장됩니다.")
            elif mode=="correct":
                prompt="기존 계약의 오입력 정보를 정정하시겠습니까?\n실제 변경은 " + (
                    "계약 변경·갱신" if form.supports_conditions else "시급 변경") + " 기능을 사용하세요."
            elif mode=="renew":
                prompt="근로계약을 갱신하시겠습니까?\n기존 계약을 보존하고 새 적용 계약을 등록합니다."
            else:
                prompt="조건 변경을 저장하시겠습니까?\n변경일 이전의 계약은 보존하고 새 적용 계약을 생성합니다."
            prompt+=f"\n{data.effective_from} ~ {end_label(data.effective_to)} / {wage_label(data.hourly_wage_krw)}"
            if form.supports_conditions is True:
                weekly=duration_label(data.weekly_contract_seconds) or "미지정"
                prompt+=f"\n{SCHEDULE_LABELS[data.schedule_type]} · 주 {weekly} / {data.weekly_contract_days or '미지정'}일"
                if data.conditions_confirmed == 0:
                    prompt += "\n기존 미확정 근로조건을 그대로 유지합니다."
                if data.schedule_type=="VARIABLE" and form.supports_variable_schedule:
                    prompt += f"\n날짜별 예정 근무: {len(data.variable_shifts)}일"
                if (original and existing_weekly_summary(original) and not existing_weekly_summary(data)):
                    prompt += "\n기존 주 소정근로시간·일수는 저장할 계약에서 미지정으로 변경됩니다."
                if original and original.variable_shifts and data.schedule_type=="FIXED":
                    prompt += "\n고정근무 전환으로 새 적용 기간의 변동근무 지정은 이어지지 않습니다."
                if data.work_weekday_mask is not None:
                    prompt += f"\n정상 근무: {weekday_label(data.work_weekday_mask)} · {clock_label(data.work_start_minute)} ~ {clock_label(data.work_end_minute)}"
                    if data.break_start_minute is not None:
                        prompt += f"\n휴게: {clock_label(data.break_start_minute)} ~ {clock_label(data.break_end_minute)}"
            preview=None
            op="register" if mode=="new" else "update" if mode=="correct" else mode
            if form.__dict__.get("supports_weekday_templates") is True:
                if data.weekday_templates:
                    work,rest=weekday_ranges(data)
                    prompt+=f"\n요일별 근무: {work}\n휴게: {rest}"
                preview=(self.operation("preview_"+op,self.employee_id,data) if mode=="new"
                         else self.operation("preview_"+op,original.term_id,data,expected=original))
                if not SchedulePreviewDialog(form,self.theme,preview.plan,prompt=prompt).show():
                    return False
                if not preview.plan.can_apply:
                    return False
            elif not confirm_save(form,self.theme,prompt):
                return False
            # Modal confirmation may have processed a logout or navigation.
            if self._closed or self.form is not form:
                return False
            self.authorize()
            options={"expected_preview":preview} if preview is not None else {}
            if mode=="new":
                result=self.operation("register",self.employee_id,data,**options)
            else:
                result=self.operation("update" if mode=="correct" else mode,
                                      original.term_id,data,expected=original,**options)
        except AuthError:
            self._auth_failed()
            return False
        except EmploymentTermValidationError as exc:
            if self.form is form:
                form.set_error(str(exc),exc.field)
            return False
        except EmploymentTermConflict as exc:
            if self.form is form:
                form.set_error(str(exc)+" 취소 후 다시 선택하세요.")
            return False
        except EmploymentTermError as exc:
            if self.form is form:
                form.set_error(str(exc))
            return False
        except Exception:
            if self.form is form:
                form.set_error("저장 여부를 확인할 수 없습니다. 계약 목록을 다시 조회하세요.")
            return False
        finally:
            if self.form is form:
                form.set_saving(False)
        if not self._closed and self.form is form:
            self._close_form()
            loaded=self.refresh(selected=result.term_id)
            if not self._closed:
                self._message("저장 완료" if loaded else "저장 완료 · 계약 목록을 다시 조회하세요.",
                              SUCCESS if loaded else NOTE_INK)
        return True

    def destroy(self):
        if self._closed:
            return
        self._closed=True
        self._close_form()
        self._rows.clear()
        self._overview=None
        self.employee_id=None
        super().destroy()
