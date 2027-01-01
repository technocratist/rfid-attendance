"""STEP 18.10.1: super-administrator authentication and employee audit viewer."""
import tkinter as tk
from tkinter import ttk
from dataclasses import replace

from app.gui.components import label, button, entry, combobox, panel
from app.gui.components.table import DataTable, TableColumn
from app.gui.components.date_picker import DatePicker
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import BG, WHITE, INK, MUTED, SUCCESS, DANGER, NOTE_INK, NOTE
from app.models.auth import AuthError
from app.services.admin_audit_query import (
    AuditQuery, AuditQueryError, AuditQueryUnavailable, CATEGORIES, EVENTS, CARD_EVENTS, SUB_EVENTS, PAGE_SIZE,
)

EVENT_OPTIONS = {"": "전체"} | {key: value[0] for key, value in EVENTS.items()} | {"CREATE": "등록 (공통)", "UPDATE": "변경 (공통)"}
EVENT_OPTIONS.update({k:v[0] for k,v in CARD_EVENTS.items()})
EVENT_OPTIONS.update({k:v[0] for k,v in SUB_EVENTS.items()})
EVENT_OPTIONS.update(CREATE="등록 (공통)", UPDATE="변경 (공통)")
COLORS = {
    "success": (SUCCESS, "#EDF9F1"),
    "failure": (DANGER, "#FFF1F2"),
    "warning": (NOTE_INK, NOTE),
    "ended": (MUTED, "#EDF1F6"),
}
COLUMNS = (
    TableColumn("time", "발생 시각 (KST)", 160, 125, stretch=False),
    TableColumn("category", "업무 유형", 110, 85, stretch=False),
    TableColumn("event", "이벤트", 155, 105, stretch=False),
    TableColumn("actor", "수행자", 160, 95, stretch=False),
    TableColumn("target", "대상", 170, 95, stretch=False),
    TableColumn("reason", "처리 사유", 220, 120, stretch=True),
)


class AuditPage(PlaceholderPage):
    def __init__(self, parent, theme, spec, navigate, *, query_loader=None, authorize_detail=None,
                 employee_id=None, on_back=None):
        self.query_loader = query_loader
        self.authorize_detail = authorize_detail
        self.employee_id = employee_id
        self.on_back = on_back
        self._rows = {}
        self._visible = False
        self._query = AuditQuery(employee_id=employee_id)
        self._has_next = False
        if query_loader is None:
            # Context-free and legacy-v1 structure tests: no DB access.
            super().__init__(parent, theme, spec, navigate)
            return
        BasePage.__init__(self, parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        filters = panel(self)
        filters.grid(row=0, column=0, sticky="ew")
        filters.columnconfigure(1, weight=1)
        filters.columnconfigure(3, weight=1)
        self.category = tk.StringVar(self, CATEGORIES[""])
        self.action = tk.StringVar(self, EVENT_OPTIONS[""])
        self.search = tk.StringVar(self)
        self.start = tk.StringVar(self)
        self.end = tk.StringVar(self)

        def field(row, col, caption, widget):
            label(filters, theme, caption, bg=WHITE, font="small").grid(
                row=row, column=col, sticky="w", padx=(8, 4), pady=4)
            widget.grid(row=row, column=col+1, sticky="ew", padx=(0, 8), pady=4)

        categories = CATEGORIES if employee_id is None else {
            key: CATEGORIES[key] for key in ("", "employees", "employment_terms", "card_assignments", "schedule_all", "work_schedules", "work_day_status", "work_schedule_substitutions","employee_leaves","attendance_records","attendance_allocations","attendance_event_reviews","weekly_attendance_confirmations")}
        self.category_box = combobox(filters, theme, values=categories.values(),
                                     textvariable=self.category, width=18)
        self.action_box = combobox(filters, theme, values=EVENT_OPTIONS.values(),
                                   textvariable=self.action, width=16)
        field(0, 0, "업무 유형", self.category_box)
        field(0, 2, "이벤트", self.action_box)
        self.search_entry = entry(filters, theme, textvariable=self.search, width=15)
        field(1, 0, "관리자", self.search_entry)
        self.search_entry.bind("<Return>", lambda e: self.refresh())
        date_fields = tk.Frame(filters, bg=WHITE)
        date_fields.columnconfigure(0, weight=1)
        date_fields.columnconfigure(2, weight=1)
        self.start_entry = DatePicker(date_fields, theme, self.start, title="시작일 선택",
                                      before_open=self._open_calendar)
        self.end_entry = DatePicker(date_fields, theme, self.end, title="종료일 선택",
                                    before_open=self._open_calendar)
        self.start_entry.grid(row=0, column=0, sticky="ew")
        label(date_fields, theme, "~", bg=WHITE).grid(row=0, column=1, padx=4)
        self.end_entry.grid(row=0, column=2, sticky="ew")
        field(1, 2, "기간", date_fields)
        controls = tk.Frame(filters, bg=WHITE)
        controls.grid(row=2, column=0, columnspan=4, sticky="ew", padx=8, pady=(2, 8))
        label(controls, theme, "아이디·이름 부분 검색 | 날짜 클릭 (공란: 전체)", 
              bg=WHITE, font="small", fg=MUTED).pack(side="left")
        self.reset_button = button(controls, "초기화", self.reset, variant="secondary")
        self.reset_button.pack(side="right", padx=(4, 0))
        self.search_button = button(controls, "조회", self.refresh)
        self.search_button.pack(side="right")

        if on_back is not None:
            scope = tk.Frame(filters, bg=WHITE)
            scope.grid(row=3, column=0, columnspan=4, sticky="ew", padx=8, pady=(0, 8))
            label(scope, theme, "선택 직원의 정보·근로계약·카드 할당·근무 일정·대타 변경 이력", bg=WHITE).pack(side="left")
            self.back_button = button(scope, "직원 상세", on_back, variant="secondary")
            self.back_button.pack(side="right")

        bar = tk.Frame(self, bg=BG)
        bar.grid(row=1, column=0, sticky="ew", pady=6)
        self.status_label = label(bar, theme, "", fg=MUTED, font="small")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.next_button = button(bar, "다음", lambda: self.turn_page(1), variant="secondary")
        self.next_button.pack(side="right")
        self.prev_button = button(bar, "이전", lambda: self.turn_page(-1), variant="secondary")
        self.prev_button.pack(side="right", padx=4)

        self.table = DataTable(self, COLUMNS, height=5)
        if employee_id is not None:
            self.table.configure(width=680,height=240)
            self.table.grid_propagate(False)
        self.table.grid(row=2, column=0, sticky="nsew")
        for tag, (fg, bg) in COLORS.items():
            self.table.tree.tag_configure(tag, foreground=fg, background=bg)
        self.table.tree.bind("<<TreeviewSelect>>", self._show_detail, add="+")
        self.table.tree.bind("<Double-1>", self._show_detail, add="+")

        detail = panel(self)
        detail.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        detail.columnconfigure(0, weight=1)
        label(detail, theme, "선택한 로그 상세", bg=WHITE, font="section").grid(
            row=0, column=0, sticky="w", padx=8, pady=(6, 2))
        self.detail_text = tk.Text(detail, height=6, width=1, wrap="word", bg=WHITE, fg=INK,
                                   font=theme.fonts["body"], relief="flat", padx=8, pady=4,
                                   state="disabled")
        self.detail_text.grid(row=1, column=0, sticky="ew")
        scroll = ttk.Scrollbar(detail, orient="vertical", command=self.detail_text.yview,
                               style="Admin.Vertical.TScrollbar")
        scroll.grid(row=1, column=1, sticky="ns")
        self.detail_text.configure(yscrollcommand=scroll.set)
        self._clear()

    def _open_calendar(self, picker):
        if not self._visible:
            return False
        try:
            self.authorize_detail()
        except AuthError:
            self._close_calendars()
            self._clear()
            self.status_label.configure(text="감사 로그 접근 권한을 확인할 수 없습니다.", fg=DANGER)
            return False
        for widget in (self.start_entry, self.end_entry):
            if widget is not picker:
                widget.close()
        return True

    def _close_calendars(self):
        self.start_entry.close()
        self.end_entry.close()

    def _detail(self, message):
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", message)
        self.detail_text.configure(state="disabled")

    def _clear(self):
        self._rows.clear()
        self.table.set_rows(())
        self._has_next = False
        self._detail("로그를 선택하면 상세 내용이 표시됩니다.")
        self.prev_button.state(["disabled"])
        self.next_button.state(["disabled"])

    def _load(self, query):
        if not self._visible or self.query_loader is None:
            return False
        self._clear()
        # A scoped detail view cannot clear its employee ID via reset,
        # pagination or an externally supplied query.
        query = replace(query, employee_id=getattr(self, 'employee_id', None))
        try:
            result = self.query_loader(query)
        except (AuthError, AuditQueryError, AuditQueryUnavailable) as exc:
            self.status_label.configure(text=str(exc), fg=DANGER)
            return False
        self._query = query
        self._has_next = result.has_next
        self._rows = {row.audit_id: row for row in result.rows}
        self.table.set_rows((row.audit_id, (row.timestamp, row.category, row.event,
                                            row.actor, row.target, row.reason))
                            for row in result.rows)
        for row in result.rows:
            self.table.tree.item(row.audit_id, tags=(row.status,))
        self.prev_button.state(["!disabled" if query.page > 0 else "disabled"])
        self.next_button.state(["!disabled" if result.has_next else "disabled"])
        start = query.page * PAGE_SIZE + 1
        message = (f"{query.page + 1} 페이지 · {start}~{start + len(result.rows) - 1}번째 기록"
                   if result.rows else "조회 결과 없음")
        self.status_label.configure(text=message, fg=MUTED)
        return True

    def refresh(self):
        self._close_calendars()
        category = next((k for k, v in CATEGORIES.items() if v == self.category.get()), "")
        action = next((k for k, v in EVENT_OPTIONS.items() if v == self.action.get()), "")
        return self._load(AuditQuery(category, action, self.search.get(),
                                     self.start.get(), self.end.get(), employee_id=getattr(self, 'employee_id', None)))

    def turn_page(self, direction):
        if direction == 1 and self._has_next or direction == -1 and self._query.page > 0:
            return self._load(replace(self._query, page=self._query.page + direction))
        return False

    def reset(self):
        self.category.set(CATEGORIES[""])
        self.action.set(EVENT_OPTIONS[""])
        for variable in (self.search, self.start, self.end):
            variable.set("")
        return self.refresh()

    def _show_detail(self, event=None):
        if not self._visible:
            return
        selected = self.table.selected_ids()
        row = self._rows.get(selected[0]) if selected else None
        if row is None:
            self._detail("로그를 선택하면 상세 내용이 표시됩니다.")
            return
        try:
            self.authorize_detail()
        except AuthError:
            self._clear()
            self.status_label.configure(text="감사 로그 접근 권한을 확인할 수 없습니다.", fg=DANGER)
            return
        self._detail(row.detail)

    def on_show(self):
        if self.query_loader is not None:
            self._visible = True
            self.refresh()

    def on_hide(self):
        self._visible = False
        if self.query_loader is not None:
            self._close_calendars()
            self._clear()

    def on_close(self):
        self.on_hide()
