"""STEP 19.10/11: employee contract wage and inclusive-period editor."""
from datetime import date
import tkinter as tk

from app.gui.components import button, checkbutton, entry, label, panel, set_invalid
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.dialogs import confirm_save
from app.gui.components.table import DataTable, TableColumn
from app.gui.employment_term_policy import (
    LAST_FINITE_DAY, STATUS_LABELS, end_label, inclusive_end, period_status,
    prepare_term, start_label, wage_label,
)
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS, NOTE_INK, BLUE
from app.infrastructure.system_clock import today_kst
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
MODE_LABELS = {
    "new": "신규 근로계약",
    "correct": "계약 정보 정정",
    "change": "시급 변경 (새 조건 등록)",
}


class EmploymentTermForm(tk.Frame):
    """Ephemeral fields, no DB/session ownership. The parent manages saves."""

    def __init__(self, parent, theme, *, employee, mode, original, save, cancel, before_calendar):
        super().__init__(parent, bg=WHITE, highlightthickness=1, highlightbackground="#DCE3ED")
        self.mode, self.original, self.employee = mode, original, employee
        self.saving = False
        self.pickers = []
        self.fields = {}
        self.columnconfigure(0, weight=1)

        label(self, theme, MODE_LABELS[mode], font="section", bg=WHITE).grid(
            row=0, column=0, sticky="w", padx=14, pady=(14,5))
        label(self, theme, f"{employee.name} · {employee.employee_code}", bg=WHITE, fg=MUTED).grid(
            row=1, column=0, sticky="w", padx=14, pady=(0,8))
        body = tk.Frame(self, bg=WHITE)
        body.grid(row=2, column=0, sticky="ew", padx=14)
        body.columnconfigure(1, weight=1)
        today = today_kst().isoformat()
        if employee.resigned_on is not None and today > employee.resigned_on:
            today = employee.hired_on
        start = ("" if mode == "change" else original.effective_from if original
                 else max(today, employee.hired_on))
        try:
            last = inclusive_end(original.effective_to) if original else ""
        except (EmploymentTermValidationError, ValueError, OverflowError):
            last = ""
        self.values = {
            "hourly_wage_krw": tk.StringVar(self, value=str(original.hourly_wage_krw) if original else ""),
            "effective_from": tk.StringVar(self, value=start),
            "effective_to": tk.StringVar(self, value=last),
        }
        self.indefinite = tk.BooleanVar(self, value=bool(original and original.effective_to is None))

        label(body, theme, "계약 시급 (원) *", bg=WHITE).grid(row=0, column=0, sticky="w", padx=(0,12), pady=5)
        wage = entry(body, theme, textvariable=self.values["hourly_wage_krw"], width=18)
        wage.grid(row=0, column=1, sticky="ew", pady=5)
        self.fields["hourly_wage_krw"] = wage
        label(body, theme, "숫자만 입력 · 최저시급 비교는 후속 개발", font="small", fg=MUTED, bg=WHITE).grid(
            row=1, column=1, sticky="w")
        label(body, theme, "시급 적용일 *" if mode=="change" else "계약 시작일 *", bg=WHITE).grid(
            row=2, column=0, sticky="w", padx=(0,12), pady=5)
        self.start_picker = DatePicker(body, theme, self.values["effective_from"],
                                      title="시급 적용일 선택" if mode=="change" else "계약 시작일 선택",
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
        if mode == "change":
            self.indefinite_box.state(["disabled"])
        self.sync_end_state()
        if mode == "new":
            hint = "근무 유형은 임시 변동근무로 저장합니다. 실제 근무 유형·소정근로시간은 후속 설정에서 확정해야 합니다."
        elif mode == "correct":
            hint = "오입력 정정 전용입니다. 실제 시급이 변경되는 경우에는 시급 변경 기능을 사용하세요."
        else:
            hint = f"기존 시급: {wage_label(original.hourly_wage_krw)}. 기존 계약의 마지막 날과 근무 조건은 유지됩니다."
        note = label(self, theme, hint, font="small", fg=NOTE_INK, bg=WHITE, wraplength=460)
        note.grid(row=3,column=0,sticky="ew",padx=14,pady=(8,2))
        note.bind("<Configure>",lambda e:note.configure(wraplength=max(100,e.width-2)))
        self.error = label(self, theme, "", font="small", fg=DANGER, bg=WHITE, wraplength=460)
        self.error.grid(row=4,column=0,sticky="ew",padx=14,pady=(0,4))
        self.error.bind("<Configure>",lambda e:self.error.configure(wraplength=max(100,e.width-2)))
        actions = tk.Frame(self,bg=WHITE)
        actions.grid(row=5,column=0,sticky="ew",padx=14,pady=(4,12))
        self.save_button = button(actions,"저장",save)
        self.save_button.pack(side="right")
        self.cancel_button = button(actions,"취소",cancel,variant="secondary")
        self.cancel_button.pack(side="right",padx=(0,8))

    def sync_end_state(self):
        fixed = self.mode == "change"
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
        return prepare_term(self.mode, original=self.original,
                            wage=self.values["hourly_wage_krw"].get(),
                            start=self.values["effective_from"].get(),
                            last_day=self.values["effective_to"].get(),
                            indefinite=self.indefinite.get())

    def set_error(self, message="", field=None):
        self.error.configure(text=message)
        for key, widget in self.fields.items():
            set_invalid(widget, key == field)
        if field in self.fields and not self.fields[field].instate(["disabled"]):
            self.fields[field].focus_set()

    def close_calendars(self):
        for picker in self.pickers:
            picker.close()

    def destroy(self):
        self.close_calendars()
        self.original = self.employee = None
        for var in self.values.values():
            var.set("")
        super().destroy()


class EmploymentTermsPanel(tk.Frame):
    """A disposable detail view inside Employee management, not a new route."""
    def __init__(self, parent, theme, *, employee_id, operation, authorize, on_back, on_auth_failed):
        super().__init__(parent,bg=BG)
        self.theme, self.employee_id = theme, employee_id
        self.operation, self.authorize = operation, authorize
        self.on_back, self.on_auth_failed = on_back, on_auth_failed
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

        summary=panel(self.list_panel)
        summary.grid(row=1,column=0,sticky="ew",pady=(8,5))
        summary.columnconfigure(0,weight=1)
        self.summary=label(summary,theme,"",font="section",bg=WHITE,wraplength=440)
        self.summary.grid(row=0,column=0,sticky="ew",padx=10,pady=(8,3))
        self.summary.bind("<Configure>",lambda e:self.summary.configure(wraplength=max(100,e.width-2)))
        self.summary_detail=label(summary,theme,"",font="small",bg=WHITE,fg=MUTED,wraplength=440)
        self.summary_detail.grid(row=1,column=0,sticky="ew",padx=10,pady=(0,8))
        self.summary_detail.bind("<Configure>",lambda e:self.summary_detail.configure(wraplength=max(100,e.width-2)))

        actions=tk.Frame(self.list_panel,bg=BG)
        actions.grid(row=2,column=0,sticky="ew",pady=(3,6))
        self.new_button=button(actions,"신규 계약",self.open_new)
        self.new_button.grid(row=0,column=0,sticky="w")
        self.correct_button=button(actions,"정보 정정",self.open_correct,variant="secondary")
        self.correct_button.grid(row=0,column=1,padx=5)
        self.change_button=button(actions,"시급 변경",self.open_change,variant="secondary")
        self.change_button.grid(row=0,column=2)
        actions.columnconfigure(3,weight=1)
        self.refresh_button=button(actions,"새로고침",self.refresh,variant="secondary")
        self.refresh_button.grid(row=0,column=4,sticky="e")

        self.table=DataTable(self.list_panel,COLUMNS,height=5)
        self.table.grid(row=3,column=0,sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._buttons(),add="+")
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
        self._buttons()

    def _buttons(self):
        if self._closed:
            return
        ready=self._overview is not None and self.form is None
        selected=bool(ready and self._selected())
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
        self.title_label.configure(text="근로계약 관리")
        self.summary.configure(text="",fg=MUTED)
        self.summary_detail.configure(text="")
        self.table.set_rows(())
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
        self._offset,self._total=view.history.offset,view.history.total
        self._rows={t.term_id:t for t in view.history.items}
        self.title_label.configure(text=f"근로계약 관리 · {view.employee.name} ({view.employee.employee_code})")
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
        self.summary_detail.configure(text=detail)
        rows=[]
        tags={}
        for t in view.history.items:
            state=period_status(t,view.employee,view.as_of,review_required=view.current_review_required)
            rows.append((t.term_id,(start_label(t.effective_from),end_label(t.effective_to),
                                  "무기한" if t.effective_to is None else "기간제",
                                  wage_label(t.hourly_wage_krw),STATUS_LABELS[state])))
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
                                     before_calendar=self._before_calendar)
        self.list_panel.grid_remove()
        self.form.grid(row=0,column=0,sticky="new")
        self.form.fields["hourly_wage_krw"].focus_set()
        return True

    def open_new(self):
        return self._open_form("new")

    def open_correct(self):
        return self._open_form("correct",self._selected())

    def open_change(self):
        return self._open_form("change",self._selected())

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
        form.saving=True
        form.save_button.state(["disabled"])
        form.close_calendars()
        try:
            self.authorize()
            form.set_error()
            data=form.data()
            validate_employee_period(form.employee,data)
            original=form.original
            mode=form.mode
            if mode=="new":
                prompt="신규 근로계약을 등록하시겠습니까?\n근무 유형은 후속 설정 전까지 임시 변동근무로 저장됩니다."
            elif mode=="correct":
                prompt="기존 계약의 오입력 정보를 정정하시겠습니까?\n실제 시급 변경은 시급 변경 기능을 사용하세요."
            else:
                prompt="시급 변경을 저장하시겠습니까?\n변경일 이전의 시급은 보존하고 새 적용 계약을 생성합니다."
            prompt+=f"\n{data.effective_from} ~ {end_label(data.effective_to)} / {wage_label(data.hourly_wage_krw)}"
            if not confirm_save(form,self.theme,prompt):
                return False
            # Modal confirmation may have processed a logout or navigation.
            if self._closed or self.form is not form:
                return False
            self.authorize()
            if mode=="new":
                result=self.operation("register",self.employee_id,data)
            else:
                result=self.operation("update" if mode=="correct" else "change",
                                      original.term_id,data,expected=original)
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
                form.saving=False
                form.save_button.state(["!disabled"])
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
