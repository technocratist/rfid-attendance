"""STEP 21 PART 2 — read-only attendance table and period search."""
import tkinter as tk
from dataclasses import replace

from app.gui.attendance_table import (
    COLUMNS, COLORS, PAGE_SIZE, PERIOD_LABELS, PERIOD_CODES, PRESET_MODES,
    WORKPLACE_FILTERS, STATUS_FILTERS, SORTABLE, period_bounds, shift_period,
    choose_anchor, criteria_from_fields, sorted_criteria, page_criteria,
    fetch_page, page_text, row_values, summary_values, scope_caption, lifetime_text,
)
from app.gui.attendance_live_refresh import (
    AttendanceLiveRefresh, live_status, start_live, stop_live, popup_open, replace_live_rows,
)
from app.gui.components import label, button, entry, combobox, panel
from app.gui.components.date_picker import DatePicker
from app.gui.components.table import DataTable
from app.gui.components.widgets import set_invalid
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import BG, WHITE, MUTED, INK, SUCCESS, DANGER
from app.infrastructure.system_clock import today_kst
from app.models.attendance_query import AttendanceQueryCriteria, AttendanceQueryError, AttendanceQueryValidationError
from app.models.auth import AuthError


class AttendancePage(PlaceholderPage):
    """Actual database pages are injected only after an authenticated login."""
    def __init__(self, parent, theme, spec, navigate, *, query_loader=None,
                 authorize=None, today=today_kst, event_loader=None,
                 detail_loader=None, can_reveal=False, scope_request=None):
        self.query_loader = query_loader
        self.scope_request = scope_request
        self._employee_scope = None
        self.authorize = authorize
        self.today = today
        self._visible = False
        self._page_visible = False
        self._active_tab = "records"
        self.event_panel = None
        self._syncing = False
        self._dirty = True
        self._page = None
        self._rows = {}
        self._query = AttendanceQueryCriteria(limit=PAGE_SIZE)
        self._live_criteria = None
        if query_loader is None:
            super().__init__(parent, theme, spec, navigate)
            return
        if authorize is None:
            raise ValueError("Attendance page requires session authorization")
        BasePage.__init__(self, parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)

        current = self.today()
        self._period = period_bounds("day", current, current)
        self._last_day = current
        self.mode = tk.StringVar(self, PERIOD_LABELS["day"])
        self.start = tk.StringVar(self, self._period.start_text)
        self.end = tk.StringVar(self, self._period.end_text)
        self.name = tk.StringVar(self)
        self.code = tk.StringVar(self)
        self.workplace = tk.StringVar(self, "전체")
        self.status = tk.StringVar(self, "전체")

        filters = panel(self)
        filters.grid(row=1, column=0, sticky="ew")
        filters.columnconfigure(0, weight=1)
        # Period controls use one compact row; calendar fields are separate.
        periods = tk.Frame(filters, bg=WHITE)
        periods.grid(row=0, column=0, sticky="ew", padx=8, pady=(7, 2))
        label(periods, theme, "조회 기간", bg=WHITE, font="small").pack(side="left", padx=(0, 6))
        self.mode_box = combobox(periods, theme, values=PERIOD_LABELS.values(),
                                 textvariable=self.mode, width=9)
        self.mode_box.pack(side="left")
        self.mode_box.bind("<<ComboboxSelected>>", lambda _e: self.change_mode())
        self.period_prev = button(periods, "‹ 이전", lambda: self.move_period(-1),
                                  variant="secondary", width=6)
        self.period_prev.pack(side="left", padx=(5, 2))
        self.period_next = button(periods, "다음 ›", lambda: self.move_period(1),
                                  variant="secondary", width=6)
        self.period_next.pack(side="left", padx=(0, 4))
        self.today_button = button(periods, "오늘", self.go_today, variant="secondary", width=5)
        self.today_button.pack(side="left")

        # All date and filter controls share the SAME grid columns. The
        # DatePicker plus its arrow occupies the same cell as the lower input.
        fields = tk.Frame(filters, bg=WHITE)
        fields.grid(row=1, column=0, sticky="ew", padx=8)
        for col in (1, 3):
            fields.columnconfigure(col, weight=1, uniform="filter")
        def place(caption, widget, row, col):
            label(fields, theme, caption, bg=WHITE, font="small").grid(
                row=row, column=col, sticky="w", pady=3, padx=(0 if col==0 else 8, 5))
            widget.grid(row=row, column=col+1, pady=3, sticky="ew")
        self.start_picker = DatePicker(fields, theme, self.start, title="조회 시작일",
                                       before_open=self._open_calendar, max_date=self.today, today=self.today)
        self.end_picker = DatePicker(fields, theme, self.end, title="조회 종료일",
                                     before_open=self._open_calendar, max_date=self.today, today=self.today)
        place("근무일", self.start_picker, 0, 0)
        delimiter = label(fields, theme, "~", bg=WHITE, font="small")
        delimiter.configure(anchor="center")
        delimiter.grid(row=0, column=2, sticky="ew", padx=(8, 5), pady=3)
        self.end_picker.grid(row=0, column=3, pady=3, sticky="ew")
        self.name_entry = entry(fields, theme, textvariable=self.name, width=11)
        self.code_entry = entry(fields, theme, textvariable=self.code, width=9)
        self.workplace_box = combobox(fields, theme, values=WORKPLACE_FILTERS,
                                      textvariable=self.workplace, width=17)
        self.status_box = combobox(fields, theme, values=STATUS_FILTERS,
                                   textvariable=self.status, width=12)
        place("이름", self.name_entry, 1, 0)
        place("사번", self.code_entry, 1, 2)
        place("소속 지점", self.workplace_box, 2, 0)
        place("근태 상태", self.status_box, 2, 2)
        self.name_entry.bind("<Return>", self._enter_search)
        self.code_entry.bind("<Return>", self._enter_search)
        self.workplace_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.status_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        actions = tk.Frame(filters, bg=WHITE)
        actions.grid(row=2, column=0, sticky="ew", padx=8, pady=(3, 7))
        self.filter_note = label(actions, theme, "이름·사번 부분 일치 · KST 근무일 기준 · 날짜 공란: 제한 없음",
                                 bg=WHITE, fg=MUTED, font="small")
        self.filter_note.pack(side="left", fill="x", expand=True)
        self.reset_button = button(actions, "초기화", self.reset, variant="secondary")
        self.reset_button.pack(side="right", padx=(5, 0))
        self.search_button = button(actions, "조회 / 새로고침", self.refresh)
        self.search_button.pack(side="right")

        # Four metrics use the *entire filter*, not only visible records.
        totals = panel(self)
        totals.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        self.metrics = {}
        for col, (key, title) in enumerate((
                ("employees", "조회 인원"), ("days", "완료 근무일수"),
                ("completed", "정상 완료"), ("worked", "순근무 합계"))):
            totals.columnconfigure(col, weight=1, uniform="metrics")
            cell = tk.Frame(totals, bg=WHITE)
            cell.grid(row=0, column=col, sticky="nsew", padx=7, pady=(5, 3))
            label(cell, theme, title, bg=WHITE, font="small", fg=MUTED).pack(anchor="w")
            self.metrics[key] = label(cell, theme, "—", bg=WHITE, font="card",
                                      fg=SUCCESS if key=="worked" else INK)
            self.metrics[key].pack(anchor="w")
        self.totals_label = label(totals, theme, "", bg=WHITE, font="small", fg=MUTED)
        self.totals_label.grid(row=1, column=0, columnspan=4, sticky="ew", padx=7)
        self.status_totals = label(totals, theme, "", bg=WHITE, font="small")
        self.status_totals.grid(row=2, column=0, columnspan=4, sticky="ew", padx=7)
        self.confirmed_totals = label(totals, theme, "", bg=WHITE, font="small", fg=MUTED)
        self.confirmed_totals.grid(row=3, column=0, columnspan=4, sticky="ew", padx=7, pady=(0, 5))

        bar = tk.Frame(self, bg=BG)
        bar.grid(row=3, column=0, sticky="ew", pady=(6, 4))
        self.result_label = label(bar, theme, "", fg=MUTED, font="small")
        self.result_label.pack(side="left", fill="x", expand=True)
        self.next_button = button(bar, "다음 페이지 ›", lambda: self.turn_page(1), variant="secondary")
        self.next_button.pack(side="right")
        self.prev_button = button(bar, "‹ 이전 페이지", lambda: self.turn_page(-1), variant="secondary")
        self.prev_button.pack(side="right", padx=(0, 4))
        self.page_label = label(bar, theme, "", font="small", fg=MUTED)
        self.page_label.pack(side="right", padx=6)
        self.live_label = label(bar, theme, "", font="small", fg=MUTED)
        self.live_label.pack(side="right", padx=6)

        self.table = DataTable(self, COLUMNS, height=6)
        # Avoid using the aggregate column widths as the window's min size;
        # the shared DataTable horizontal scrollbar exposes narrow-window overflow.
        self.table.configure(width=500, height=150)
        self.table.grid_propagate(False)
        self.table.grid(row=4, column=0, sticky="nsew")
        for status_code, (fg, bg) in COLORS.items():
            self.table.tree.tag_configure(str(status_code), foreground=fg, background=bg)
        for tag,fg,bg in (("정상 근무","#156b47","#ebf9f2"),("허용 범위 내 정상","#2054a8","#ebf4ff"),
                          ("지각 의심","#9d330f","#fff1eb"),("조퇴 의심","#884899","#f9edff"),
                          ("초과근무 의심","#935700","#fff6dc")):
            self.table.tree.tag_configure(tag,foreground=fg,background=bg)
        self._headings()
        footer = label(self, theme, "전체 조건 집계 · 정상 완료 기록만 시간 합산 · 등록 휴게 기준 · 시각 비교는 확정·급여 판정과 별개",
              font="small", fg=MUTED)
        footer.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        self._record_widgets = (filters, totals, bar, self.table, footer)
        top = tk.Frame(self,bg=BG)
        top.grid(row=0,column=0,sticky="ew")
        top.columnconfigure(0,weight=1)
        self.employee_scope_bar = panel(top)
        self.employee_scope_bar.grid(row=1,column=0,sticky="ew",pady=(0,5))
        self.employee_scope_bar.columnconfigure(0,weight=1)
        self.employee_scope_label = label(self.employee_scope_bar,theme,"",font="section",bg=WHITE)
        self.employee_scope_label.grid(row=0,column=0,sticky="w",padx=8,pady=5)
        self.clear_employee_button = button(self.employee_scope_bar,"직원 고정 해제",self.clear_employee_scope,variant="secondary")
        self.clear_employee_button.grid(row=0,column=1,padx=4,pady=5)
        self.employee_list_button = button(self.employee_scope_bar,"직원 목록",lambda:self.navigate("employees"),variant="secondary")
        self.employee_list_button.grid(row=0,column=2,padx=(0,8),pady=5)
        self.employee_scope_bar.grid_remove()
        self.lifetime_label = label(totals,theme,"",bg=WHITE,font="small",fg=SUCCESS)
        self.lifetime_label.grid(row=4,column=0,columnspan=4,sticky="ew",padx=7,pady=(0,4))
        self.lifetime_label.grid_remove()
        if (event_loader is None) != (detail_loader is None):
            raise ValueError("Both event loaders are required")
        if event_loader is not None:
            from app.gui.pages.attendance_events import AttendanceEventsPanel
            tabs = tk.Frame(top,bg=BG)
            tabs.grid(row=0,column=0,sticky="ew",pady=(0,5))
            self.records_tab = button(tabs,"근무 기록",self.show_records)
            self.records_tab.pack(side="left")
            self.events_tab = button(tabs,"RFID 이벤트",self.show_events,variant="secondary")
            self.events_tab.pack(side="left",padx=5)
            self.related_button = button(tabs,"선택 근무 관련 이벤트",self.show_related,variant="secondary")
            self.related_button.pack(side="right")
            self.table.tree.bind("<<TreeviewSelect>>",self._related_selection,add="+")
            self.event_panel = AttendanceEventsPanel(self, theme, query_loader=event_loader,
                detail_loader=detail_loader, authorize=authorize, can_reveal=can_reveal,
                today=lambda:self.today())
            self._tab_states()
        for var in (self.name, self.code, self.workplace, self.status):
            var.trace_add("write", self._filter_changed)
        for var in (self.start, self.end):
            var.trace_add("write", self._date_changed)
        self._clear_results()
        self._period_buttons()
        self._live_timer = AttendanceLiveRefresh(self, self._auto_refresh)

    def _enter_search(self, _event):
        self.refresh()
        return "break"

    def _headings(self):
        for col in COLUMNS:
            caption = col.title
            if col.key == self._query.sort_by:
                caption += " ▼" if self._query.descending else " ▲"
            options = {"text": caption}
            if col.key in SORTABLE:
                options["command"] = lambda key=col.key: self.sort_by(key)
            self.table.tree.heading(col.key, **options)

    def _clear_results(self):
        self._page = None
        self._rows.clear()
        self.table.set_rows(())
        for widget in self.metrics.values():
            widget.configure(text="—")
        for widget in (self.totals_label, self.status_totals, self.confirmed_totals, self.page_label):
            widget.configure(text="")
        self.prev_button.state(["disabled"])
        self.next_button.state(["disabled"])
        lifetime = self.__dict__.get("lifetime_label")
        if lifetime is not None:
            lifetime.configure(text="")
            lifetime.grid_remove()
        related = self.__dict__.get("related_button")
        if related is not None:
            related.state(["disabled"])

    def _set_result(self, text, *, error=False):
        self.result_label.configure(text=text, fg=DANGER if error else MUTED)

    def _mark_dirty(self):
        if self._syncing or not self._visible:
            return
        if not self._dirty:
            self._clear_results()
        self._dirty = True
        self._live_criteria = None
        live_status(self, "editing")
        self._set_result("검색 조건 변경 · 조회 버튼으로 적용")

    def _filter_changed(self, *_args):
        self._mark_dirty()

    def _date_changed(self, *_args):
        if self._syncing:
            return
        self._period = None
        self.mode.set(PERIOD_LABELS["custom"])
        self._period_buttons()
        self._mark_dirty()

    def _period_buttons(self):
        if self._period is None:
            prev = nxt = None
        else:
            current = self.today()
            prev = shift_period(self._period, -1, current)
            nxt = shift_period(self._period, 1, current)
        self.period_prev.state(["!disabled" if prev else "disabled"])
        self.period_next.state(["!disabled" if nxt else "disabled"])

    def _set_period(self, mode, anchor=None):
        self._syncing = True
        try:
            self.mode.set(PERIOD_LABELS[mode])
            if mode in PRESET_MODES:
                now = self.today()
                self._period = period_bounds(mode, anchor or now, now)
                self.start.set(self._period.start_text)
                self.end.set(self._period.end_text)
            elif mode == "all":
                self._period = None
                self.start.set("")
                self.end.set("")
            else:
                # Direct-date selection retains existing range until the user edits.
                self._period = None
        finally:
            self._syncing = False
        self._period_buttons()

    def change_mode(self):
        if not self._visible:
            return False
        mode = PERIOD_CODES.get(self.mode.get())
        if mode is None:
            return False
        self._close_calendars()
        self._set_period(mode, choose_anchor(self.start.get(), self.today()))
        if mode == "custom":
            self._mark_dirty()
            return True
        return self.refresh()

    def move_period(self, direction):
        if not self._visible or self._period is None:
            return False
        self._close_calendars()
        now = self.today()
        # Recalculate clamping in case the system date changed since last query.
        base = period_bounds(self._period.mode, self._period.anchor, now)
        target = shift_period(base, direction, now)
        if target is None:
            self._period_buttons()
            return False
        self._set_period(target.mode, target.anchor)
        return self.refresh()

    def go_today(self):
        if not self._visible:
            return False
        self._close_calendars()
        mode = PERIOD_CODES.get(self.mode.get(), "day")
        self._set_period(mode if mode in PRESET_MODES else "day", self.today())
        return self.refresh()

    def reset(self):
        if not self._visible:
            return False
        self._close_calendars()
        self._syncing = True
        try:
            for var in (self.name, self.code):
                var.set("")
            self.workplace.set("전체")
            self.status.set("전체")
        finally:
            self._syncing = False
        scope = self.__dict__.get("_employee_scope")
        self._query = AttendanceQueryCriteria(limit=PAGE_SIZE,employee_id=scope.employee_id if scope else None)
        self._headings()
        self._set_period("all" if scope else "day", self.today())
        return self.refresh()

    def _open_calendar(self, picker):
        if not self._visible:
            return False
        try:
            self.authorize()
        except AuthError:
            stop_live(self)
            self._close_calendars()
            self._clear_results()
            self._set_result("관리자 세션을 확인할 수 없습니다.", error=True)
            return False
        for widget in (self.start_picker, self.end_picker):
            if widget is not picker:
                widget.close()
        return True

    def _close_calendars(self):
        for picker in (self.start_picker, self.end_picker):
            picker.close()

    def _invalid(self, field=None):
        for key, widget in (
            ("employee_name", self.name_entry), ("employee_code", self.code_entry),
            ("workplace_code", self.workplace_box), ("status", self.status_box),
            ("start_date", self.start_picker.field), ("end_date", self.end_picker.field),
        ):
            set_invalid(widget, key == field)

    def refresh(self):
        if not self._visible:
            return False
        self._close_calendars()
        self._invalid()
        if self._period is not None:
            self._roll_period()
        self._last_day = self.today()
        try:
            scope = self.__dict__.get("_employee_scope")
            criteria = criteria_from_fields(
                employee_id=scope.employee_id if scope else None,
                name="" if scope else self.name.get(), code="" if scope else self.code.get(),
                workplace="전체" if scope else self.workplace.get(),
                status=self.status.get(), start=self.start.get(), end=self.end.get(),
                sort_by=self._query.sort_by, descending=self._query.descending,
                limit=PAGE_SIZE, today=self.today())
        except AttendanceQueryValidationError as exc:
            self._live_criteria = None
            live_status(self, "editing")
            self._clear_results()
            self._dirty = True
            self._invalid(exc.field)
            self._set_result(str(exc), error=True)
            return False
        return self._load(criteria)

    def _roll_period(self):
        """Keep a current preset current across midnight; leave historical dates alone."""
        current = self.today()
        previous = self.__dict__.get("_last_day", current)
        self._last_day = current
        if self._period is None:
            return False
        old = self._period
        anchor = current if current != previous and old.start <= previous <= old.end else old.anchor
        target = period_bounds(old.mode, anchor, current)
        if target == old:
            return False
        self._set_period(target.mode, target.anchor)
        return True

    def _auto_refresh(self):
        if not self._visible:
            return False
        criteria = self.__dict__.get("_live_criteria")
        if criteria is None:
            return False
        if popup_open(self):
            try:
                self.authorize()
            except AuthError as exc:
                self._close_calendars()
                self._clear_results()
                self._dirty = True
                stop_live(self)
                self._set_result(str(exc), error=True)
                return False
            live_status(self, "popup")
            return False
        if self._roll_period():
            criteria = replace(criteria, start_date=self.start.get(), end_date=self.end.get(), offset=0)
        return self._load(criteria, automatic=True)

    def _load(self, criteria, *, automatic=False):
        if not self._visible:
            return False
        old_page = self._page
        self._live_criteria = criteria
        if not automatic:
            self._clear_results()
            self._dirty = True
        try:
            applied, page = fetch_page(self.query_loader, criteria)
        except (AuthError, AttendanceQueryError) as exc:
            self._clear_results()
            self._dirty = True
            self._invalid(getattr(exc, "field", None))
            self._set_result(str(exc), error=True)
            if isinstance(exc, AuthError):
                stop_live(self)
            else:
                live_status(self, "error")
            return False
        if not self._visible:
            return False
        scope = self.__dict__.get("_employee_scope")
        if scope is not None:
            # Never render an unscoped/mismatched response, including zero-row cases.
            if (applied.employee_id != scope.employee_id or page.employee is None
                    or page.employee.employee_id != scope.employee_id or page.lifetime_statistics is None
                    or any(row.employee_id != scope.employee_id for row in page.items)):
                self._clear_results()
                self._dirty = True
                stop_live(self)
                self._set_result("직원 고정 조회 결과를 확인할 수 없습니다.", error=True)
                return False
            self._employee_scope = page.employee
            if self.__dict__.get("employee_scope_label") is not None:
                self.employee_scope_label.configure(text="직원 고정: "+scope_caption(page.employee))
                self.lifetime_label.configure(text=lifetime_text(page.lifetime_statistics))
                self.lifetime_label.grid()
        self._query, self._page = applied, page
        self._live_criteria = applied
        self._rows = {row.record_id: row for row in page.items}
        rows_changed = old_page is None or old_page.items != page.items or old_page.offset != page.offset
        if automatic and rows_changed:
            replace_live_rows(self.table, ((row.record_id, row_values(row)) for row in page.items),
                              ((row.record_id, (getattr(row,"timing_label","").split(" · ")[0] or str(row.status))) for row in page.items))
        elif not automatic:
            self.table.set_rows((row.record_id, row_values(row)) for row in page.items)
            for row in page.items:
                self.table.tree.item(row.record_id, tags=((getattr(row,"timing_label","").split(" · ")[0] or str(row.status)),))
        values = summary_values(page.statistics)
        for key, widget in self.metrics.items():
            widget.configure(text=values[key])
        self.totals_label.configure(text=values["totals"])
        self.status_totals.configure(text=values["statuses"])
        self.confirmed_totals.configure(text=values["confirmed"])
        if not automatic:
            self._headings()
        self._dirty = False
        self._set_result(page_text(page))
        pages = max(1, (page.total + applied.limit - 1)//applied.limit)
        self.page_label.configure(text=f"{applied.offset//applied.limit+1}/{pages}")
        self.prev_button.state(["!disabled" if applied.offset > 0 and page.total > 0 else "disabled"])
        self.next_button.state(["!disabled" if applied.offset + applied.limit < page.total else "disabled"])
        if not automatic:
            self.table.tree.yview_moveto(0)
        if self.__dict__.get("event_panel") is not None:
            self._related_selection()
        start_live(self)
        live_status(self, "ok")
        return True

    def turn_page(self, direction):
        if not self._visible or self._dirty or self._page is None:
            return False
        target = page_criteria(self._query, self._page.total, direction)
        return False if target is None else self._load(target)

    def sort_by(self, key):
        if not self._visible or self._dirty or self._page is None or key not in SORTABLE:
            return False
        return self._load(sorted_criteria(self._query, key))

    def _related_selection(self, _event=None):
        if self.__dict__.get("related_button") is not None:
            row = self._selected_record()
            self.related_button.state(["!disabled" if row else "disabled"])
            self.related_button.configure(text=(f"관련 이벤트 · 검토 이력 {row.review_history_count}건"
                                                if row else "선택 근무 관련 이벤트"))

    def _selected_record(self):
        if not self._visible or self._dirty:
            return None
        ids = self.table.selected_ids()
        return self._rows.get(ids[0]) if len(ids)==1 else None

    def _tab_states(self):
        self.records_tab.configure(style="Admin.Primary.TButton" if self._active_tab=="records" else "Admin.Secondary.TButton")
        self.events_tab.configure(style="Admin.Primary.TButton" if self._active_tab=="events" else "Admin.Secondary.TButton")
        self._related_selection()

    def _tab_authorized(self):
        if not self._page_visible or self.event_panel is None:
            return False
        try:
            self.authorize()
            return True
        except AuthError:
            return False

    def show_related(self):
        row = self._selected_record()
        if row is None:
            return False
        return self.show_events(row.record_id, f"{row.work_date} · {row.employee_name} ({row.employee_code})")

    def show_events(self, record_id=None, caption=None):
        if not self._tab_authorized():
            return False
        scope = self.__dict__.get("_employee_scope")
        if scope is not None and record_id is not None:
            row = self._selected_record()
            if row is None or row.record_id != record_id or row.employee_id != scope.employee_id:
                return False
        if self._active_tab=="events" and record_id is None:
            return self.event_panel.refresh()
        self._hide_records()
        for widget in self._record_widgets:
            widget.grid_remove()
        if record_id is not None:
            self.event_panel.set_scope(record_id,caption or record_id)
        elif self._active_tab=="records" and self.event_panel._scope_id is not None:
            self.event_panel.clear_scope()
        self._active_tab="events"
        self.event_panel.grid(row=1,column=0,rowspan=5,sticky="nsew")
        self._tab_states()
        return self.event_panel.on_show()

    def show_records(self):
        if not self._tab_authorized():
            return False
        if self._active_tab=="records":
            return self.refresh()
        self.event_panel.on_hide()
        self.event_panel.grid_remove()
        for widget in self._record_widgets:
            widget.grid()
        self._active_tab="records"
        self._visible=True
        self._tab_states()
        start_live(self)
        return self.refresh()

    def _apply_employee_scope(self, scope):
        """Prepare both tabs without querying; the route's on_show loads exact scope."""
        self._employee_scope = scope
        self._hide_records()
        event = self.__dict__.get("event_panel")
        if event is not None:
            event.on_hide()
            event.grid_remove()
            event.set_employee_scope(scope.employee_id if scope else None)
        for widget in self._record_widgets:
            widget.grid()
        self._active_tab = "records"
        if scope is not None:
            self.employee_scope_label.configure(text="직원 고정: "+scope_caption(scope))
            self.employee_scope_bar.grid()
        else:
            self.employee_scope_label.configure(text="")
            self.employee_scope_bar.grid_remove()
        self._syncing = True
        try:
            self.name.set("")
            self.code.set("")
            self.workplace.set("전체")
            self.status.set("전체")
        finally:
            self._syncing = False
        for widget in (self.name_entry,self.code_entry,self.workplace_box):
            widget.state(["disabled" if scope else "!disabled"])
        self.filter_note.configure(text="직원 UUID 고정 · KST 근무일 기준 · 날짜 공란: 제한 없음" if scope else "이름·사번 부분 일치 · KST 근무일 기준 · 날짜 공란: 제한 없음")
        self._query = AttendanceQueryCriteria(limit=PAGE_SIZE,employee_id=scope.employee_id if scope else None)
        self._headings()
        self._set_period("all" if scope else "day",self.today())
        if event is not None:
            self._tab_states()

    def clear_employee_scope(self):
        if not self._page_visible or self.__dict__.get("_employee_scope") is None:
            return False
        try:
            self.authorize()
        except AuthError:
            return False
        self._apply_employee_scope(None)
        self._visible = True
        start_live(self)
        return self.refresh()

    def open_comparison_record(self,record):
        """Embedded STEP 21, with exact identity even for split or overnight tags."""
        from datetime import date
        self.authorize()
        scope=self.scope_request()
        if scope.employee_id!=record.employee_id:
            raise AttendanceQueryError("직원 정보가 일치하지 않습니다.")
        self._page_visible=True
        self._apply_employee_scope(scope)
        self.employee_list_button.grid_remove()
        self.clear_employee_button.grid_remove()
        day=date.fromisoformat(record.work_date)
        if day<=self.today():
            self._set_period("day",day)
        self._visible=True
        start_live(self)
        if not self.refresh():return False
        while record.record_id not in self._rows:
            if not self.turn_page(1):
                self._set_result("연결된 기록이 변경되었습니다. 달력에서 다시 조회하세요.",error=True)
                return False
        self.table.tree.selection_set(record.record_id)
        self.table.tree.focus(record.record_id)
        self.table.tree.see(record.record_id)
        self._related_selection()
        return True

    def on_show(self):
        if self.query_loader is not None:
            self._page_visible = True
            request = self.__dict__.get("scope_request")
            scope = request() if request is not None else None
            if scope is not None:
                self._apply_employee_scope(scope)
            if self.__dict__.get("event_panel") is not None and self._active_tab=="events":
                return self.event_panel.on_show()
            self._visible = True
            start_live(self)
            return self.refresh()

    def _hide_records(self):
        self._visible = False
        stop_live(self)
        if self.query_loader is not None:
            self._close_calendars()
            self._clear_results()
            self._dirty = True
            self._set_result("")

    def on_hide(self):
        self._page_visible = False
        self._hide_records()
        if self.__dict__.get("event_panel") is not None:
            self.event_panel.on_hide()
        if self.__dict__.get("_employee_scope") is not None:
            # Sidebar revisit is a fresh general view, not a stale employee scope.
            self._apply_employee_scope(None)

    def on_close(self):
        self.on_hide()
        if self.__dict__.get("event_panel") is not None:
            self.event_panel.on_close()
        if self.query_loader is not None:
            self._syncing = True
            try:
                self.name.set("")
                self.code.set("")
                self._query = AttendanceQueryCriteria(limit=PAGE_SIZE)
            finally:
                self._syncing = False
