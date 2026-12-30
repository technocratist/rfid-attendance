"""Employee enrollment, editing, employment status and STEP 19.15 roster.

All DB work passes through the authenticated application/services.
"""
import tkinter as tk

from app.gui.components import label, button, entry, combobox, panel
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.dialogs import confirm_save, confirm_delete
from app.gui.components.table import DataTable
from app.gui.employee_roster import COLUMNS, STATUSES, row_values
from app.gui.components.widgets import set_invalid
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS, NOTE_INK
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.employee_roster import EmployeeRosterItem
from app.models.employment_term import EmploymentTermError
from app.models.employee import EmployeeInput, EmployeeError, EmployeeValidationError, EmployeeConflict, EMPLOYEE_POSITIONS, WORKPLACES
from app.services.employee_policy import normalize_employee

STATUS_CODES = {label: code for code, label in STATUSES.items()}
WORKPLACE_CODES = {label: code for code, label in WORKPLACES.items()}
ALL_STATUS = "전체"
PAGE_LIMIT = 50


class EmployeeForm(tk.Frame):
    """One ephemeral form; no persistence or session ownership."""
    def __init__(self, parent, theme, *, branch, employee, save, cancel, before_calendar):
        super().__init__(parent, bg=WHITE, highlightthickness=1, highlightbackground="#DCE3ED")
        self.employee = employee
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
        self.note = label(self, theme, "", font="small", bg=WHITE, fg=NOTE_INK, wraplength=440)
        self.note.grid(row=2, column=0, sticky="ew", padx=14, pady=(3, 2))
        self.note.bind("<Configure>", lambda e: self.note.configure(wraplength=max(100, e.width-2)))
        self.fields["status"].bind("<<ComboboxSelected>>", lambda _e: self._status_hint())
        self._status_hint()
        self.error = label(self, theme, "", font="small", fg=DANGER, bg=WHITE, wraplength=440)
        self.error.grid(row=3, column=0, sticky="ew", padx=14, pady=(2, 3))
        self.error.bind("<Configure>", lambda e: self.error.configure(wraplength=max(100, e.width-2)))
        actions = tk.Frame(self, bg=WHITE)
        actions.grid(row=4, column=0, sticky="ew", padx=14, pady=(3, 12))
        self.save_button = button(actions, "저장", save)
        self.save_button.pack(side="right")
        self.cancel_button = button(actions, "취소", cancel, variant="secondary")
        self.cancel_button.pack(side="right", padx=(0, 8))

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
        for var in self.values.values():
            var.set("")
        super().destroy()


class EmployeesPage(PlaceholderPage):
    def __init__(self, parent, theme, spec, navigate, *, operation=None, authorize=None, term_operation=None):
        self.operation = operation
        self.authorize = authorize
        self.term_operation = term_operation
        self.terms_view = None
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
        self.new_button = button(toolbar, "직원 신규 등록", self.open_new)
        self.new_button.grid(row=0, column=2, sticky="e", padx=10, pady=8)
        self.terms_button = None
        if term_operation is not None:
            self.terms_button = button(toolbar, "근로계약 관리", self.open_terms, variant="secondary")
            self.terms_button.grid(row=0, column=1, sticky="e", padx=(0, 2), pady=8)
        filters = tk.Frame(self.list_panel, bg=BG)
        filters.grid(row=1, column=0, sticky="ew", pady=8)
        filters.columnconfigure(0, weight=1)
        self.keyword = tk.StringVar(self)
        self.status = tk.StringVar(self, value=ALL_STATUS)
        self.search_entry = entry(filters, theme, textvariable=self.keyword, width=12)
        self.search_entry.grid(row=0, column=0, sticky="ew")
        self.search_entry.bind("<Return>", lambda _e: self.refresh())
        self.status_box = combobox(filters, theme, values=(ALL_STATUS, *STATUSES.values()),
                                   textvariable=self.status, width=12)
        self.status_box.grid(row=0, column=1, padx=5, sticky="ew")
        self.search_button = button(filters, "조회", self.refresh)
        self.search_button.grid(row=0, column=2)
        self.edit_button = button(filters, "선택 직원 수정", self.open_selected, variant="secondary")
        self.edit_button.grid(row=0, column=3, padx=(5,0))
        self.delete_button = button(filters, "직원 삭제", self.delete_selected, variant="danger")
        self.delete_button.grid(row=0, column=4, padx=(5,0))
        label(filters, theme, "이름 · 사번 · 전화번호 · 직책 검색", font="small", fg=MUTED).grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(3,0))
        self.table = DataTable(self.list_panel, COLUMNS, height=10)
        # The natural Treeview width is the sum of all 17 columns. Do not
        # propagate that width into the root's screen-based minimum; the
        # viewport expands with the window and scrolls the remaining columns.
        self.table.configure(width=680, height=300)
        self.table.grid_propagate(False)
        self.table.grid(row=2, column=0, sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>", self._selection_changed, add="+")
        self.table.tree.bind("<Double-1>", self._double_click, add="+")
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

    def _live(self):
        return self._visible and self.operation is not None

    def _list_live(self):
        return self._live() and getattr(self, "terms_view", None) is None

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
        # Leave refresh enabled for a corrected/migrated DB, while visible.
        enable(self.search_button, self._list_live() and self.form is None)

    def _selection_changed(self, _event=None):
        self._buttons()

    def _double_click(self, event):
        row = self.table.tree.identify_row(event.y)
        if row in self._rows:
            self.table.tree.selection_set(row)
            self.open_selected()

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
        self.keyword.set("")
        self.status.set(ALL_STATUS)
        self._filters = ("", None)
        self._close_terms()
        self._close_form()
        self._clear_list()
        self._message("관리자 세션을 확인할 수 없습니다.", DANGER)

    def _load(self, keyword, status, offset):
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
            result = loader(method, keyword=keyword, status=status, limit=PAGE_LIMIT, offset=offset)
            # If a concurrent update shrank the last page, return to the first.
            if offset and not result.items:
                result = loader(method, keyword=keyword, status=status, limit=PAGE_LIMIT, offset=0)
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
        self._offset, self._total = result.offset, result.total
        self._rows = {item.employee.employee_id: item.employee for item in items}
        self.table.set_rows((item.employee.employee_id,
                             row_values(item, contract_available=self.term_operation is not None))
                            for item in items)
        for index, item in enumerate(items):
            employee = item.employee
            self.table.tree.item(employee.employee_id,
                                 tags=("admin_odd" if index % 2 else "admin_even", employee.status))
        self._message(f"총 {result.total}명 · {result.offset // PAGE_LIMIT + 1} 페이지")
        self._buttons()
        return True

    def refresh(self):
        return self._load(self.keyword.get(), STATUS_CODES.get(self.status.get()), 0)

    def turn_page(self, direction):
        if direction not in (-1, 1):
            return False
        offset = self._offset + direction * PAGE_LIMIT
        if not 0 <= offset < self._total:
            return False
        return self._load(*self._filters, offset)

    def _open_form(self, employee):
        if not self._list_live() or self.form is not None or self._branch is None:
            return False
        try:
            self.authorize()
        except AuthError:
            self._auth_failed()
            return False
        self.form = EmployeeForm(self, self.theme, branch=self._branch,
                                 employee=employee, save=self.save, cancel=self.cancel,
                                 before_calendar=self._before_calendar)
        self.list_panel.grid_remove()
        self.form.grid(row=0, column=0, sticky="new")
        self.form.fields["employee_code"].focus_set()
        return True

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

    def open_terms(self):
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
                                    on_auth_failed=self._auth_failed)
        self.terms_view = view
        self.list_panel.grid_remove()
        view.grid(row=0,column=0,sticky="nsew")
        self._buttons()
        return view.refresh()

    def _close_terms(self):
        view = getattr(self, "terms_view", None)
        if view is not None:
            self.terms_view = None
            view.destroy()
            self.list_panel.grid()
            self._buttons()

    def _return_from_terms(self):
        if not self._live() or self.terms_view is None:
            return False
        employee_id = self.terms_view.employee_id
        self._close_terms()
        loaded = self._load(*self._filters, self._offset)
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
        form, self.form = self.form, None
        if form is not None:
            form.destroy()
        self.list_panel.grid()
        self._buttons()

    def cancel(self):
        if not self._live() or self.form is None or self.form.saving:
            return False
        self._close_form()
        return self.refresh()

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
            if not confirm_save(form, self.theme, prompt):
                return False
            # The confirmation dialog runs a local wait loop. Logout, timeout,
            # navigation and destruction may have occurred while waiting.
            if not self._live() or self.form is not form:
                return False
            self.authorize()
            if employee is None:
                result = self.operation("register", data)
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
        except EmployeeError as exc:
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
        self._delete_pending = None
        if self.operation is not None:
            self._close_terms()
            self._close_form()
            self._branch = None
            self.branch_label.configure(text="")
            self.keyword.set("")
            self.status.set(ALL_STATUS)
            self._filters = ("", None)
            self._clear_list()
            self._message("")

    def on_close(self):
        self.on_hide()
