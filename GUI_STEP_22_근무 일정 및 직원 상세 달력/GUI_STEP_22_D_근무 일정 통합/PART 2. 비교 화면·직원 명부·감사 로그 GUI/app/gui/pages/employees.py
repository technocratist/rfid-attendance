"""Employee enrollment, editing, employment status and STEP 19.15 roster.

All DB work passes through the authenticated application/services.
"""
import tkinter as tk

from app.gui.components import label, button, entry, combobox, panel
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.dialogs import confirm_save, confirm_delete, _exists
from app.gui.components.table import DataTable
from app.gui.employee_roster import COLUMNS, STATUSES, row_values
from app.gui.components.widgets import set_invalid
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS, NOTE_INK
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.rfid_card import RfidCardError, RfidCard, mask_uid
from scripts.windows_autostart import AlreadyRunning
from app.models.employee_roster import EmployeeRosterItem
from app.models.employment_term import EmploymentTermError
from app.models.employee import EmployeeInput, EmployeeError, EmployeeValidationError, EmployeeConflict, EMPLOYEE_POSITIONS, WORKPLACES
from app.services.employee_policy import normalize_employee

STATUS_CODES = {label: code for code, label in STATUSES.items()}
WORKPLACE_CODES = {label: code for code, label in WORKPLACES.items()}
ALL_STATUS = "전체"
PAGE_LIMIT = 50
SEARCH_TARGETS = {"전체": "all", "이름": "name", "사번": "code", "전화번호": "phone"}
WORKPLACE_FILTERS = {"전체": None, **WORKPLACE_CODES, "미지정": ""}
POSITION_FILTERS = {"전체": None, **{p: p for p in EMPLOYEE_POSITIONS},
                    "미지정": "", "기타 직책": "__other__"}


class EmployeeForm(tk.Frame):
    """One ephemeral form; no persistence or session ownership."""
    def __init__(self, parent, theme, *, branch, employee, save, cancel, before_calendar, choose_card=None):
        super().__init__(parent, bg=WHITE, highlightthickness=1, highlightbackground="#DCE3ED")
        self.employee = employee
        self.card_choice = None
        self.saving = False
        self.pickers = []
        self.fields = {}
        self.values = {}
        self.columnconfigure(0, weight=1)
        heading = "직원 기본 정보 수정" if employee is not None else "직원 신규 등록"
        label(self, theme, heading, font="card", bg=WHITE).grid(
            row=0, column=0, sticky="ew", padx=14, pady=(12, 5))
        body = tk.Frame(self, bg=WHITE)
        body.grid(row=1, column=0, sticky="ew", padx=14)
        body.columnconfigure(1, weight=1, uniform="input")
        body.columnconfigure(3, weight=1, uniform="input")

        def field(key, title, initial, row, col, *, kind="text"):
            variable = tk.StringVar(self, value=initial or "")
            self.values[key] = variable
            label(body, theme, title, bg=WHITE).grid(
                row=row, column=col, sticky="w", padx=(0 if col == 0 else 12, 5), pady=5)
            if kind == "date":
                # Unlike audit dates, employment dates may be in the future.
                widget = DatePicker(body, theme, variable, title=title,
                                    max_date=lambda: MAX_DATE, before_open=before_calendar)
                self.pickers.append(widget)
                self.fields[key] = widget.field
            elif kind in ("position", "workplace"):
                options = EMPLOYEE_POSITIONS if kind == "position" else tuple(WORKPLACES.values())
                widget = combobox(body, theme, values=options, textvariable=variable, width=12)
                self.fields[key] = widget
            elif kind == "status":
                widget = combobox(body, theme, values=STATUSES.values(), textvariable=variable, width=12)
                if employee is None:
                    widget.state(["disabled"])
                self.fields[key] = widget
            else:
                widget = entry(body, theme, textvariable=variable, width=12,
                               state="readonly" if kind == "readonly" else "normal")
                self.fields[key] = widget
            widget.grid(row=row, column=col+1, sticky="ew", pady=5)

        data = employee.as_input() if employee else EmployeeInput("", "", today_kst().isoformat())
        field("employee_code", "사번 *", data.employee_code, 0, 0)
        field("name", "이름 *", data.name, 0, 2)
        field("phone", "전화번호", data.phone, 1, 0)
        field("position", "직책", data.position, 1, 2, kind="position")
        field("workplace_code", "소속 지점 *", WORKPLACES.get(data.workplace_code, ""), 2, 0, kind="workplace")
        field("hired_on", "입사일 *", data.hired_on, 2, 2, kind="date")
        field("status", "재직 상태", STATUSES.get(data.status, data.status), 3, 0, kind="status")
        field("resigned_on", "퇴직일", data.resigned_on, 3, 2, kind="date")
        if employee is None and choose_card is not None:
            card_panel=panel(self)
            card_panel.grid(row=2,column=0,sticky="ew",padx=14,pady=(8,3))
            label(card_panel,theme,"RFID 카드 (선택 사항)",font="section",bg=WHITE).pack(anchor="w",padx=10,pady=(8,3))
            self.card_summary=label(card_panel,theme,"미할당 · 직원 정보만 저장할 수 있습니다.",bg=WHITE,fg=MUTED)
            self.card_summary.pack(anchor="w",padx=10)
            card_actions=tk.Frame(card_panel,bg=WHITE)
            card_actions.pack(fill="x",padx=10,pady=6)
            for title,command in (("미할당 카드 선택",lambda:choose_card(False)),
                                  ("신규 카드 읽기",lambda:choose_card(True)),
                                  ("선택 해제",lambda:self.set_card_choice(None))):
                widget=button(card_actions,title,command,variant="secondary")
                widget.pack(side="left",padx=(0,6))
                widget.bind("<Return>",lambda _e:"break")
                widget.bind("<KP_Enter>",lambda _e:"break")
        self.note = label(self, theme, "", font="small", bg=WHITE, fg=NOTE_INK, wraplength=440)
        self.note.grid(row=3, column=0, sticky="ew", padx=14, pady=(3, 2))
        self.note.bind("<Configure>", lambda e: self.note.configure(wraplength=max(100, e.width-2)))
        self.fields["status"].bind("<<ComboboxSelected>>", lambda _e: self._status_hint())
        self._status_hint()
        self.error = label(self, theme, "", font="small", fg=DANGER, bg=WHITE, wraplength=440)
        self.error.grid(row=4, column=0, sticky="ew", padx=14, pady=(2, 3))
        self.error.bind("<Configure>", lambda e: self.error.configure(wraplength=max(100, e.width-2)))
        actions = tk.Frame(self, bg=WHITE)
        actions.grid(row=5, column=0, sticky="ew", padx=14, pady=(3, 12))
        self.save_button = button(actions, "저장", save)
        self.save_button.pack(side="right")
        self.cancel_button = button(actions, "취소", cancel, variant="secondary")
        self.cancel_button.pack(side="right", padx=(0, 8))

    def set_card_choice(self,choice):
        self.card_choice=choice
        if hasattr(self,"card_summary"):
            text="미할당 · 직원 정보만 저장할 수 있습니다." if choice is None else (
                f"{choice.card_number} · {mask_uid(choice.uid)} · "+
                ("기존 카드 선택" if isinstance(choice,RfidCard) else "신규 카드 정보 입력")+
                " (직원 저장 시 함께 처리)")
            self.card_summary.configure(text=text)

    def _status_hint(self):
        status = STATUS_CODES.get(self.values["status"].get())
        hints = {
            "ACTIVE": "예정 퇴직일 입력 가능 · 퇴직일 이후 태그는 차단됩니다. 재활성화 시 퇴직일도 확인하세요.",
            "INACTIVE": "휴직 / 비활성 직원은 출퇴근 카드 처리가 제한됩니다.",
            "RESIGNED": "퇴직일 필수 · 즉시 출퇴근 차단. 미종료 근무 및 유효 카드 할당을 먼저 처리하세요.",
        }
        self.note.configure(text=hints.get(status, ""))

    def data(self):
        v = self.values
        return EmployeeInput(v["employee_code"].get(), v["name"].get(), v["hired_on"].get(),
                             v["phone"].get(), v["position"].get(),
                             STATUS_CODES.get(v["status"].get(), ""),
                             v["resigned_on"].get(),
                             WORKPLACE_CODES.get(v["workplace_code"].get(), v["workplace_code"].get()))

    def set_error(self, message="", field=None):
        self.error.configure(text=message)
        for key, widget in self.fields.items():
            set_invalid(widget, key == field)
        if field in self.fields:
            self.fields[field].focus_set()

    def close_calendars(self):
        for picker in self.pickers:
            picker.close()

    def destroy(self):
        self.close_calendars()
        self.employee = None
        self.card_choice = None
        for var in self.values.values():
            var.set("")
        super().destroy()


class EmployeesPage(PlaceholderPage):
    def __init__(self, parent, theme, spec, navigate, *, operation=None, authorize=None, term_operation=None,
                 audit_loader=None, authorize_audit=None, card_operation=None, lock_factory=None, attendance_opener=None, calendar_loader=None, edit_operation=None, substitution_operation=None,comparison_loader=None,attendance_factory=None):
        self.operation = operation
        self.attendance_opener = attendance_opener
        self.edit_operation = edit_operation
        self.substitution_operation = substitution_operation
        self.calendar_loader = calendar_loader
        self.comparison_loader=comparison_loader
        self.attendance_factory=attendance_factory
        self.monthly=None
        self.calendar_view = None
        self._calendar_origin = None
        self.authorize = authorize
        self.card_operation,self.lock_factory=card_operation,lock_factory
        self.card_dialog=None
        self.term_operation = term_operation
        self.terms_view = None
        self.audit_view = None
        self.audit_loader = audit_loader
        self.authorize_audit = authorize_audit
        self._criteria = {}
        self._visible = False
        self._branch = None
        self._rows = {}
        self._offset = self._total = 0
        self._filters = ("", None)
        self.form = None
        self._delete_pending = None
        if operation is None:
            # Legacy / context-free navigation remains data-free.
            super().__init__(parent, theme, spec, navigate)
            return
        BasePage.__init__(self, parent, theme, spec, navigate)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.list_panel = tk.Frame(self, bg=BG)
        self.list_panel.grid(row=0, column=0, sticky="nsew")
        self.list_panel.columnconfigure(0, weight=1)
        self.list_panel.rowconfigure(2, weight=1)

        toolbar = panel(self.list_panel)
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(0, weight=1)
        self.branch_label = label(toolbar, theme, "", font="section", bg=WHITE)
        self.branch_label.grid(row=0, column=0, sticky="w", padx=10, pady=8)
        if comparison_loader is not None:
            self.monthly_button=button(toolbar,"월별 대타",self.open_monthly,variant="secondary",width=10)
            self.monthly_button.grid(row=0,column=3,padx=(0,8))
        self.new_button = button(toolbar, "직원 신규 등록", self.open_new)
        self.new_button.grid(row=0, column=2, sticky="e", padx=10, pady=8)
        self.terms_button = None
        if term_operation is not None:
            self.terms_button = button(toolbar, "근로계약 관리", self.open_terms, variant="secondary")
            self.terms_button.grid(row=0, column=1, sticky="e", padx=(0, 2), pady=8)
        filters = tk.Frame(self.list_panel, bg=BG)
        filters.grid(row=1, column=0, sticky="ew", pady=8)
        filters.columnconfigure(2, weight=1)
        self.keyword = tk.StringVar(self)
        self.search_target = tk.StringVar(self, value="전체")
        self.status = tk.StringVar(self, value=ALL_STATUS)
        self.workplace = tk.StringVar(self, value="전체")
        self.position = tk.StringVar(self, value="전체")
        label(filters, theme, "검색 대상", font="small").grid(row=0,column=0,sticky="w",padx=(0,4))
        self.target_box = combobox(filters, theme, values=SEARCH_TARGETS,
                                   textvariable=self.search_target, width=9)
        self.target_box.grid(row=0,column=1,sticky="ew",padx=(0,5))
        self.search_entry = entry(filters, theme, textvariable=self.keyword, width=12)
        self.search_entry.grid(row=0, column=2, columnspan=3, sticky="ew")
        self.search_entry.bind("<Return>", lambda _e: self.refresh())
        self.search_button = button(filters, "조회", self.refresh)
        self.search_button.grid(row=0, column=5,padx=(5,0))
        self.reset_button = button(filters, "초기화", self.reset, variant="secondary")
        self.reset_button.grid(row=0,column=6,padx=(5,0))

        filter_row = tk.Frame(filters,bg=BG)
        filter_row.grid(row=1,column=0,columnspan=7,sticky="ew",pady=(5,0))
        filter_row.columnconfigure(1,weight=1)
        filter_row.columnconfigure(3,weight=1)
        filter_row.columnconfigure(5,weight=1)
        def filter_box(col, caption, variable, values, width):
            label(filter_row,theme,caption,font="small").grid(row=0,column=col,sticky="w",padx=(0,4))
            box = combobox(filter_row,theme,values=values,textvariable=variable,width=width)
            box.grid(row=0,column=col+1,sticky="ew",padx=(0,8 if col<4 else 0))
            box.bind("<<ComboboxSelected>>",lambda _e:self.refresh())
            return box
        self.workplace_box = filter_box(0,"소속 지점",self.workplace,WORKPLACE_FILTERS,18)
        self.position_box = filter_box(2,"직책",self.position,POSITION_FILTERS,10)
        self.status_box = filter_box(4,"재직 상태",self.status,(ALL_STATUS,*STATUSES.values()),12)

        actions = tk.Frame(filters,bg=BG)
        actions.grid(row=2,column=0,columnspan=7,sticky="ew",pady=(5,0))
        label(actions,theme,"열 제목: 정렬 · 더블클릭: 상세",font="small",fg=MUTED).pack(side="left")
        self.delete_button = button(actions,"직원 삭제",self.delete_selected,variant="danger")
        self.delete_button.pack(side="right")
        self.edit_button = button(actions,"선택 직원 수정",self.open_selected,variant="secondary")
        self.edit_button.pack(side="right",padx=5)
        self.detail_button = button(actions,"직원 상세",self.open_detail,variant="secondary")
        self.detail_button.pack(side="right")
        if calendar_loader is not None:
            self.calendar_button = button(actions,"직원 상세 달력",self.open_selected_calendar,variant="secondary")
            self.calendar_button.pack(side="right",padx=5)
        self.table = DataTable(self.list_panel, COLUMNS, height=10)
        # The natural Treeview width is the sum of all 17 columns. Do not
        # propagate that width into the root's screen-based minimum; the
        # viewport expands with the window and scrolls the remaining columns.
        self.table.configure(width=680, height=300)
        self.table.grid_propagate(False)
        self.table.grid(row=2, column=0, sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>", self._selection_changed, add="+")
        self.table.tree.bind("<Double-1>", self._double_click, add="+")
        self.table.tree.bind("<Return>", lambda _e: self.open_detail(), add="+")
        for column in COLUMNS:
            self.table.tree.heading(column.key, command=lambda key=column.key: self.sort_column(key))
        self._update_headings()
        for code, color in (("ACTIVE", SUCCESS), ("INACTIVE", NOTE_INK), ("RESIGNED", MUTED)):
            self.table.tree.tag_configure(code, foreground=color)

        bottom = tk.Frame(self.list_panel, bg=BG)
        bottom.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        bottom.columnconfigure(0, weight=1)
        self.message = label(bottom, theme, "", font="small", fg=MUTED, wraplength=300)
        self.message.grid(row=0, column=0, sticky="ew")
        self.message.bind("<Configure>", lambda e: self.message.configure(wraplength=max(100,e.width-2)))
        self.prev_button = button(bottom, "이전", lambda: self.turn_page(-1), variant="secondary")
        self.prev_button.grid(row=0, column=1, padx=4)
        self.next_button = button(bottom, "다음", lambda: self.turn_page(1), variant="secondary")
        self.next_button.grid(row=0, column=2)
        self._buttons()

    def open_monthly(self):
        if not self._list_live() or self.form is not None or self._delete_pending:return False
        try:self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        from app.gui.pages.monthly_substitutions import MonthlyRoster
        self.monthly=MonthlyRoster(self)
        self.list_panel.grid_remove()
        self.monthly.grid(row=0,column=0,sticky="nsew")
        return self.monthly.refresh()

    def close_monthly(self):
        if self.__dict__.get("monthly") is not None:
            self.monthly.close_child()
            self.monthly.destroy()
            self.monthly=None
            self.list_panel.grid()
            if self._visible:
                try:self.authorize()
                except AuthError:self._auth_failed()

    def _live(self):
        return self._visible and self.operation is not None

    def _list_live(self):
        return (self._live() and self.__dict__.get("monthly") is None and getattr(self, "terms_view", None) is None
                and self.__dict__.get("calendar_view") is None)

    def _buttons(self):
        ready = self._list_live() and self._branch is not None and self.form is None
        def enable(widget, permitted):
            widget.state(["!disabled" if permitted else "disabled"])
        enable(self.new_button, ready)
        enable(self.edit_button, ready and any(i in self._rows for i in self.table.selected_ids()))
        enable(self.delete_button, ready and self._delete_pending is None and any(i in self._rows for i in self.table.selected_ids()))
        enable(self.prev_button, ready and self._offset > 0)
        enable(self.next_button, ready and self._offset + PAGE_LIMIT < self._total)
        if self.terms_button is not None:
            enable(self.terms_button, ready and self._delete_pending is None and any(i in self._rows for i in self.table.selected_ids()))
        if self.__dict__.get("calendar_button") is not None:
            enable(self.calendar_button, ready and self._delete_pending is None and any(i in self._rows for i in self.table.selected_ids()))
        # Leave refresh enabled for a corrected/migrated DB, while visible.
        enable(self.search_button, self._list_live() and self.form is None)
        if hasattr(self, "reset_button"):
            enable(self.reset_button, self._list_live() and self.form is None)
            enable(self.detail_button, ready and self._delete_pending is None and any(i in self._rows for i in self.table.selected_ids()))

    def _selection_changed(self, _event=None):
        self._buttons()

    def _double_click(self, event):
        if self.table.tree.identify_region(event.x, event.y) != "cell":
            return False
        row = self.table.tree.identify_row(event.y)
        if row in self._rows:
            self.table.tree.selection_set(row)
            return self.open_detail()

    def _message(self, text, color=MUTED):
        self.message.configure(text=text, fg=color)

    def _clear_list(self):
        self._rows.clear()
        self._total = self._offset = 0
        self.table.set_rows(())
        self._buttons()

    def _auth_failed(self):
        self._branch = None
        self.branch_label.configure(text="")
        self._reset_controls()
        self._close_card_dialog()
        self._close_audit()
        self._close_calendar()
        self._close_terms()
        self._close_form()
        self._clear_list()
        self._message("관리자 세션을 확인할 수 없습니다.", DANGER)

    def _load(self, keyword, status, offset, **criteria):
        if not self._list_live() or self.form is not None:
            return False
        self._branch = None
        self.branch_label.configure(text="")
        self._clear_list()
        try:
            self._branch = self.operation("branch_info")
            self.branch_label.configure(text="출퇴근 DB 지점: " + self._branch[0])
            # One authenticated snapshot for the employees and current terms.
            # Context-free legacy callers may not supply a contract operation.
            loader = self.term_operation or self.operation
            method = "roster" if self.term_operation is not None else "search"
            result = loader(method, keyword=keyword, status=status, limit=PAGE_LIMIT, offset=offset, **criteria)
            # If a concurrent update shrank the last page, return to the first.
            if offset and not result.items:
                result = loader(method, keyword=keyword, status=status, limit=PAGE_LIMIT, offset=0, **criteria)
            if self.term_operation is not None:
                items = result.items
                self.branch_label.configure(text=f"출퇴근 DB 지점: {self._branch[0]} · 계약 기준일: {result.as_of} KST")
            else:
                items = tuple(EmployeeRosterItem(e, None) for e in result.items)
        except AuthError:
            self._auth_failed()
            return False
        except (EmployeeError, EmploymentTermError) as exc:
            self._message(str(exc), DANGER)
            self._buttons()
            return False
        except Exception:
            self._message("직원 정보를 조회할 수 없습니다. 다시 시도하세요.", DANGER)
            self._buttons()
            return False
        self._filters = (keyword, status)
        self._criteria = dict(criteria)
        self._offset, self._total = result.offset, result.total
        self._rows = {item.employee.employee_id: item.employee for item in items}
        self.table.set_rows((item.employee.employee_id,
                             row_values(item, contract_available=self.term_operation is not None))
                            for item in items)
        for index, item in enumerate(items):
            employee = item.employee
            self.table.tree.item(employee.employee_id,
                                 tags=("admin_odd" if index % 2 else "admin_even", employee.status))
        self._message(f"검색 결과 {result.total}명 · "
                      f"{result.offset // PAGE_LIMIT + 1} / {max(1,(result.total+PAGE_LIMIT-1)//PAGE_LIMIT)} 페이지")
        self._update_headings()
        self._buttons()
        return True

    def _update_headings(self):
        criteria = getattr(self, "_criteria", {})
        key = criteria.get("sort_by") or "code"
        direction = " ▼" if criteria.get("descending") else " ▲"
        for col in COLUMNS:
            self.table.tree.heading(col.key, text=col.title + (direction if col.key == key else ""))

    def _reset_controls(self):
        self.keyword.set("")
        self.status.set(ALL_STATUS)
        for field in ("search_target", "workplace", "position"):
            if hasattr(self, field):
                getattr(self, field).set("전체")
        self._filters = ("", None)
        self._criteria = {}
        self._update_headings()

    def reset(self):
        if not self._list_live() or self.form is not None:
            return False
        self._reset_controls()
        return self.refresh()

    def refresh(self):
        current = getattr(self, "_criteria", {})
        criteria = dict(search_target=SEARCH_TARGETS[self.search_target.get()],
                        workplace=WORKPLACE_FILTERS[self.workplace.get()],
                        position=POSITION_FILTERS[self.position.get()],
                        sort_by=current.get("sort_by"), descending=current.get("descending", False))
        return self._load(self.keyword.get(), STATUS_CODES.get(self.status.get()), 0, **criteria)

    def sort_column(self, key):
        if not self._list_live() or self.form is not None or key not in {c.key for c in COLUMNS}:
            return False
        criteria = dict(self._criteria)
        previous = criteria.get("sort_by") or "code"
        criteria.update(sort_by=key, descending=not criteria.get("descending", False) if key == previous else False)
        return self._load(*self._filters, 0, **criteria)

    def turn_page(self, direction):
        if direction not in (-1, 1):
            return False
        offset = self._offset + direction * PAGE_LIMIT
        if not 0 <= offset < self._total:
            return False
        return self._load(*self._filters, offset, **getattr(self,"_criteria",{}))

    def _open_form(self, employee, *, from_detail=False):
        if (not self._live() or (not from_detail and not self._list_live())
                or self.form is not None or self._branch is None):
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        self.form = EmployeeForm(self, self.theme, branch=self._branch,
                                 employee=employee, save=self.save, cancel=self.cancel,
                                 before_calendar=self._before_calendar,
                                 **({"choose_card":self._choose_employee_card} if employee is None and self.__dict__.get("card_operation") is not None else {}))
        self.list_panel.grid_remove()
        if from_detail:
            self.terms_view.grid_remove()
        self.form.grid(row=0, column=0, sticky="new")
        self.form.fields["employee_code"].focus_set()
        return True

    def _close_card_dialog(self):
        dialog=self.__dict__.get("card_dialog")
        self.card_dialog=None
        if _exists(dialog):
            dialog.destroy()

    def _choose_employee_card(self,new):
        form=self.form
        if not self._live() or form is None or form.employee is not None or form.saving or self.card_dialog is not None:
            return False
        from app.gui.card_history import CardChoiceDialog, NewCardDraftDialog
        lock=None
        try:
            self.authorize()
            form.close_calendars()
            if new:
                if self.lock_factory is None:
                    return False
                lock=self.lock_factory()
                lock.acquire()
                dialog=NewCardDraftDialog(form,self.theme,branch=self._branch,authorize=self.authorize)
            else:
                dialog=CardChoiceDialog(form,self.theme,operation=self.card_operation,authorize=self.authorize)
            self.card_dialog=dialog
            choice=dialog.show()
            if choice is not None and self._live() and self.form is form:
                self.authorize()
                form.set_card_choice(choice)
                form.set_error()
                return True
        except AlreadyRunning:
            if self.form is form:
                form.set_error("직원용 CLI/GUI를 정상 종료한 후 신규 카드를 읽으세요.")
        except AuthError:
            self._auth_failed()
        except RfidCardError as exc:
            if self.form is form:
                form.set_error(str(exc))
        except Exception:
            if self.form is form:
                form.set_error("카드 선택을 시작할 수 없습니다. DB 및 잠금 상태를 확인하세요.")
        finally:
            self._close_card_dialog()
            if lock is not None:
                lock.close()
        return False

    def _open_employee_cards(self):
        view=self.terms_view
        if (not self._live() or view is None or view.form is not None or self.form is not None
                or self.audit_view is not None or self.card_dialog is not None
                or self.__dict__.get("calendar_view") is not None):
            return False
        try:
            self.authorize()
            employee=self.operation("get",view.employee_id)
            from app.gui.card_history import CardHistoryDialog
            dialog=CardHistoryDialog(self,self.theme,operation=self.card_operation,authorize=self.authorize,
                                     employee=employee,branch=self._branch,lock_factory=self.lock_factory)
            self.card_dialog=dialog
            dialog.show()
            if self._live() and self.terms_view is view:
                view.refresh()
            return True
        except AuthError:
            self._auth_failed()
        except (EmployeeError,RfidCardError) as exc:
            if self.terms_view is view:
                view._message(str(exc),DANGER)
        except Exception:
            if self.terms_view is view:
                view._message("직원 카드 정보를 열 수 없습니다.",DANGER)
        finally:
            self._close_card_dialog()
        return False

    def open_new(self):
        return self._open_form(None)

    def open_selected(self):
        if not self._list_live() or self.form is not None:
            return False
        ids = self.table.selected_ids()
        if not ids or ids[0] not in self._rows:
            return False
        try:
            employee = self.operation("get", ids[0])
        except AuthError:
            self._auth_failed()
            return False
        except EmployeeError as exc:
            self._message(str(exc), DANGER)
            return False
        except Exception:
            self._message("직원 정보를 조회할 수 없습니다.", DANGER)
            return False
        return self._open_form(employee)

    def open_detail(self):
        return self.open_terms(detail=True) if self.term_operation is not None else self.open_selected()

    def open_terms(self, *, detail=False):
        if (not self._list_live() or self.form is not None or self._branch is None
                or self._delete_pending is not None or self.term_operation is None):
            return False
        ids = self.table.selected_ids()
        if not ids or ids[0] not in self._rows:
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        from app.gui.pages.employment_terms import EmploymentTermsPanel
        view = EmploymentTermsPanel(self, self.theme, employee_id=ids[0],
                                    operation=self.term_operation, authorize=self.authorize,
                                    on_back=self._return_from_terms,
                                    on_auth_failed=self._auth_failed,
                                    detail=detail, on_edit=self._edit_from_detail if detail else None,
                                    on_audit=self._open_employee_audit if detail and self.audit_loader is not None else None,
                                    **({"on_cards":self._open_employee_cards} if detail and self.__dict__.get("card_operation") is not None else {}),
                                    **({"on_attendance":self._open_employee_attendance} if detail and self.__dict__.get("attendance_opener") is not None else {}),
                                    **({"on_calendar":self._open_detail_calendar} if detail and self.__dict__.get("calendar_loader") is not None else {}))
        self.terms_view = view
        self.list_panel.grid_remove()
        view.grid(row=0,column=0,sticky="nsew")
        self._buttons()
        return view.refresh()

    def open_selected_calendar(self):
        if (not self._list_live() or self._branch is None or self.form is not None
                or self._delete_pending is not None or self.__dict__.get("calendar_loader") is None
                or self.card_dialog is not None):
            return False
        ids=self.table.selected_ids()
        if len(ids)!=1 or ids[0] not in self._rows:return False
        return self._open_calendar(ids[0],"list")

    def _open_detail_calendar(self):
        view=self.terms_view
        if (not self._live() or view is None or not view.detail_mode or view._overview is None
                or view.form is not None or self.form is not None or self.audit_view is not None
                or self.card_dialog is not None or self.__dict__.get("calendar_view") is not None
                or self.__dict__.get("calendar_loader") is None):
            return False
        return self._open_calendar(view.employee_id,"detail")

    def _open_calendar(self,employee_id,origin):
        try:self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
        child=EmployeeScheduleCalendar(self,self.theme,self.spec,self.navigate,
                employee_id=employee_id,query_loader=self.calendar_loader,authorize=self.authorize,
                comparison_loader=self.__dict__.get("comparison_loader"),
                attendance_factory=self.__dict__.get("attendance_factory"),
                substitution_operation=self.__dict__.get("substitution_operation"),
                on_back=self._return_from_calendar,edit_operation=self.__dict__.get("edit_operation"))
        self.calendar_view=child
        self._calendar_origin=origin
        if origin=="detail":self.terms_view.grid_remove()
        else:self.list_panel.grid_remove()
        child.grid(row=0,column=0,sticky="nsew")
        self._buttons()
        child.on_show()
        return True

    def _close_calendar(self):
        child=self.__dict__.get("calendar_view")
        if child is not None:
            self.calendar_view=None
            self._calendar_origin=None
            child.on_close()
            child.destroy()
            if self.terms_view is not None:self.terms_view.grid()
            else:self.list_panel.grid()

    def _return_from_calendar(self):
        child=self.__dict__.get("calendar_view")
        if not self._live() or child is None:return False
        try:self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        employee_id=child.employee_id
        origin=self._calendar_origin
        self._close_calendar()
        if origin=="detail" and self.terms_view is not None:
            ids=self.terms_view.table.selected_ids()
            return self.terms_view._load(self.terms_view._offset,selected=ids[0] if ids else None)
        loaded=self._load(*self._filters,self._offset,**self._criteria)
        if loaded and employee_id in self._rows:
            self.table.tree.selection_set(employee_id)
            self.table.tree.see(employee_id)
        return loaded

    def _open_employee_attendance(self):
        view=self.terms_view
        if (not self._live() or view is None or not view.detail_mode or view._overview is None
                or self.form is not None or view.form is not None or self.audit_view is not None
                or self.card_dialog is not None or self.attendance_opener is None
                or self.__dict__.get("calendar_view") is not None):
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        opened=self.attendance_opener(view.employee_id)
        if not opened and self._live() and self.terms_view is view:
            view._message("직원 출퇴근 기록을 열 수 없습니다. 다시 조회하세요.",DANGER)
        return opened

    def _edit_from_detail(self):
        view = self.terms_view
        if not self._live() or view is None or self.audit_view is not None or self.form is not None or view.form is not None or self.__dict__.get("calendar_view") is not None:
            return False
        try:
            employee = self.operation("get", view.employee_id)
        except AuthError:
            self._auth_failed()
            return False
        except EmployeeError as exc:
            view._message(str(exc), DANGER)
            return False
        except Exception:
            view._message("직원 정보를 조회할 수 없습니다.", DANGER)
            return False
        return self._open_form(employee, from_detail=True)

    def _open_employee_audit(self):
        view = self.terms_view
        if (not self._live() or view is None or view.form is not None or self.form is not None
                or self.audit_view is not None or self.audit_loader is None or self.authorize_audit is None
                or self.__dict__.get("calendar_view") is not None):
            return False
        try:
            self.authorize_audit()
        except AuthError:
            self._auth_failed()
            return False
        from app.gui.pages.audit import AuditPage
        audit = AuditPage(self, self.theme, self.spec, self.navigate,
                          query_loader=self.audit_loader, authorize_detail=self.authorize_audit,
                          employee_id=view.employee_id, on_back=self._return_from_audit)
        self.audit_view = audit
        view.grid_remove()
        audit.grid(row=0,column=0,sticky="nsew")
        audit.on_show()
        return True

    def _close_audit(self):
        view = getattr(self, "audit_view", None)
        if view is not None:
            self.audit_view = None
            view.on_close()
            view.destroy()

    def _return_from_audit(self):
        if not self._live() or self.audit_view is None or self.terms_view is None:
            return False
        self._close_audit()
        self.terms_view.grid()
        return self.terms_view.refresh()

    def _close_terms(self):
        view = getattr(self, "terms_view", None)
        if view is not None:
            self.terms_view = None
            view.destroy()
            self.list_panel.grid()
            self._buttons()

    def _return_from_terms(self):
        if not self._live() or self.terms_view is None or self.audit_view is not None or self.form is not None or self.__dict__.get("calendar_view") is not None:
            return False
        employee_id = self.terms_view.employee_id
        self._close_terms()
        loaded = self._load(*self._filters, self._offset, **getattr(self,"_criteria",{}))
        if loaded and employee_id in self._rows:
            self.table.tree.selection_set(employee_id)
            self.table.tree.see(employee_id)
        return loaded

    def delete_selected(self):
        if not self._list_live() or self.form is not None or self._delete_pending is not None:
            return False
        ids = self.table.selected_ids()
        employee = self._rows.get(ids[0]) if ids else None
        if employee is None:
            return False
        token = object()
        self._delete_pending = token
        self._buttons()
        try:
            self.authorize()
            if not confirm_delete(self, self.theme, "선택한 직원을 삭제하시겠습니까? 목록과 RFID 처리에서 제외되며 기존 근무·급여 이력은 보존됩니다."):
                return False
            if not self._list_live() or self._delete_pending is not token or self.form is not None:
                return False
            self.authorize()
            self.operation("delete", employee.employee_id, expected_revision=employee.revision)
        except AuthError:
            if self._live():
                self._auth_failed()
            return False
        except EmployeeError as exc:
            if self._live():
                self._message(str(exc), DANGER)
            return False
        except Exception:
            if self._live():
                self._message("삭제 여부를 확인할 수 없습니다. 목록을 다시 조회하세요.", DANGER)
            return False
        finally:
            if self._delete_pending is token:
                self._delete_pending = None
                if self._live():
                    self._buttons()
        if self._live():
            loaded = self.refresh()
            if self._branch is not None:
                self._message("직원 삭제 완료" if loaded else "삭제 완료 · 목록을 다시 조회하세요.",
                              SUCCESS if loaded else NOTE_INK)
        return True

    def _before_calendar(self, picker):
        if not self._live() or self.form is None or self.form.saving:
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        for other in self.form.pickers:
            if other is not picker:
                other.close()
        return True

    def _close_form(self):
        self._close_card_dialog()
        form, self.form = self.form, None
        if form is not None:
            form.destroy()
        if getattr(self, "terms_view", None) is not None:
            self.terms_view.grid()
        else:
            self.list_panel.grid()
        self._buttons()

    def cancel(self):
        if not self._live() or self.form is None or self.form.saving:
            return False
        self._close_form()
        view = getattr(self, "terms_view", None)
        return view.refresh() if view is not None else self.refresh()

    def save(self):
        form = self.form
        if not self._live() or form is None or form.saving:
            return False
        form.saving = True
        form.save_button.state(["disabled"])
        form.close_calendars()
        try:
            self.authorize()
            form.set_error()
            employee = form.employee
            data = normalize_employee(form.data(), legacy_position=employee.position if employee else None)
            if employee is None and not data.workplace_code:
                raise EmployeeValidationError("workplace_code", "소속 지점을 선택하세요.")
            if employee is None and (data.status != "ACTIVE"):
                raise EmployeeValidationError("status", "신규 직원은 재직 상태로 등록하세요.")
            if employee is not None and data == employee.as_input():
                form.set_error("변경된 내용이 없습니다.")
                return False
            prompt = "신규 직원을 등록하시겠습니까?" if employee is None else "직원 정보 변경 사항을 저장하시겠습니까?"
            if employee is not None and data.status != employee.status:
                prompt += f"\n재직 상태: {STATUSES[employee.status]} → {STATUSES[data.status]}"
                if data.status != "ACTIVE":
                    prompt += "\nRFID 출퇴근이 즉시 제한됩니다."
            choice=form.__dict__.get("card_choice") if employee is None else None
            if choice is not None:
                prompt+="\n선택한 RFID 카드도 함께 할당합니다. 실패 시 직원 등록도 취소됩니다."
            if not confirm_save(form, self.theme, prompt):
                return False
            # The confirmation dialog runs a local wait loop. Logout, timeout,
            # navigation and destruction may have occurred while waiting.
            if not self._live() or self.form is not form:
                return False
            self.authorize()
            if employee is None:
                result = self.operation("register", data, **({"card":choice} if choice is not None else {}))
            else:
                result = self.operation("update", employee.employee_id, data,
                                        expected_revision=employee.revision)
        except AuthError:
            if self._live():
                self._auth_failed()
            return False
        except EmployeeValidationError as exc:
            if self.form is form:
                form.set_error(str(exc), exc.field)
            return False
        except EmployeeConflict as exc:
            if self.form is form:
                form.set_error(str(exc) + " 취소 후 다시 선택하세요.")
            return False
        except (EmployeeError,RfidCardError) as exc:
            if self.form is form:
                form.set_error(str(exc))
            return False
        except Exception:
            if self.form is form:
                form.set_error("직원 정보 저장 여부를 확인할 수 없습니다. 다시 조회하세요.")
            return False
        finally:
            if self.form is form:
                form.saving = False
                form.save_button.state(["!disabled"])
        if self._live() and self.form is form:
            self._close_form()
            view = getattr(self, "terms_view", None)
            if view is not None:
                loaded = view.refresh()
                if loaded:
                    view._message("저장 완료", SUCCESS)
                return True
            if hasattr(self, "search_target"):
                self._reset_controls()
                self.search_target.set("사번")
            self.keyword.set(result.employee_code)
            self.status.set(ALL_STATUS)
            loaded = self.refresh()
            if loaded and result.employee_id in self._rows:
                self.table.tree.selection_set(result.employee_id)
                self.table.tree.see(result.employee_id)
            if self._live() and self._branch is not None:
                self._message("저장 완료" if loaded else "저장 완료 · 목록을 다시 조회하세요.",
                              SUCCESS if loaded else NOTE_INK)
        return True

    def on_show(self):
        if self.operation is not None:
            self._visible = True
            self.refresh()

    def on_hide(self):
        self._visible = False
        self.close_monthly()
        self._delete_pending = None
        if self.operation is not None:
            self._close_card_dialog()
            self._close_audit()
            self._close_calendar()
            self._close_terms()
            self._close_form()
            self._branch = None
            self.branch_label.configure(text="")
            self._reset_controls()
            self._clear_list()
            self._message("")

    def on_close(self):
        self.on_hide()
