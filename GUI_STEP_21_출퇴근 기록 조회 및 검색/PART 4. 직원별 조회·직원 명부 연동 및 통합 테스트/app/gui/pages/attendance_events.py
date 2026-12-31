"""Authenticated RFID event list and transient event detail (read only)."""
import tkinter as tk
from tkinter import ttk

from app.gui.attendance_event_table import (
    EVENT_COLUMNS, EVENT_COLORS, SORTABLE_EVENTS, OUTCOME_FILTERS, REASON_FILTERS,
    CLOCK_FILTERS, SOURCE_FILTERS, REVIEW_FILTERS, event_criteria, event_values,
    event_tag, sort_events, safe_detail_text, privileged_uid_text,
)
from app.gui.attendance_table import WORKPLACE_FILTERS, PAGE_SIZE, fetch_page, page_criteria, page_text
from app.gui.components import button, combobox, entry, label, panel
from app.gui.components.date_picker import DatePicker
from app.gui.components.table import DataTable
from app.gui.components.widgets import set_invalid
from app.gui.styles import BG, WHITE, MUTED, DANGER
from app.models.attendance_query import AttendanceEventCriteria, AttendanceQueryError
from app.models.auth import AuthError, SUPER_ADMIN


class EventDetailDialog(tk.Toplevel):
    """Masked by default; raw text is temporary and is never added to list data."""
    def __init__(self, owner, theme, detail, *, detail_loader, authorize, can_reveal, on_close):
        super().__init__(owner)
        self._closed = False
        self._uid_job = self._focus_job = None
        self._revealed = False
        self._on_close = on_close
        self.event_id = detail.event.event_id
        self._loader = detail_loader
        self._authorize = authorize
        self._can_reveal = can_reveal
        self.title("원본 RFID 이벤트 상세")
        self.transient(owner.winfo_toplevel())
        self.configure(bg=WHITE)
        self.geometry("760x590")
        self.minsize(370, 310)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<FocusOut>", self._schedule_focus_check, add="+")
        self.bind("<Unmap>", lambda e: self.hide_uid() if e.widget is self else None, add="+")
        box = tk.Frame(self, bg=WHITE, padx=14, pady=12)
        box.pack(fill="both", expand=True)
        label(box, theme, "RFID 이벤트 상세", bg=WHITE, font="section").pack(anchor="w", pady=(0,8))
        frame = tk.Frame(box, bg=WHITE)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0,weight=1)
        frame.columnconfigure(0,weight=1)
        body = tk.Text(frame, wrap="word", font=theme.fonts["body"], bg=WHITE,
                       relief="flat", padx=5, pady=5, width=1, height=1)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=body.yview)
        body.configure(yscrollcommand=scroll.set)
        body.grid(row=0,column=0,sticky="nsew")
        scroll.grid(row=0,column=1,sticky="ns")
        body.insert("1.0",safe_detail_text(detail))
        body.configure(state="disabled")
        self.uid_label = label(box, theme, "", bg=WHITE, font="small", fg=DANGER)
        self.uid_label.configure(wraplength=680, justify="left")
        self.uid_label.pack(anchor="w", fill="x", pady=4)
        self.note = label(box,theme,"",bg=WHITE,font="small",fg=MUTED)
        self.note.pack(anchor="w")
        buttons = tk.Frame(box,bg=WHITE)
        buttons.pack(fill="x")
        button(buttons,"닫기",self.destroy,variant="secondary").pack(side="right")
        self.reveal_button = None
        if can_reveal:
            self.reveal_button = button(buttons,"UID 원문 보기",self.toggle_uid,variant="secondary")
            self.reveal_button.pack(side="right",padx=5)
            self.note.configure(text="UID 원문은 최고 관리자만 15초간 조회할 수 있습니다.")
        else:
            self.note.configure(text="카드 UID 원문은 최고 관리자만 조회할 수 있습니다.")

    def _cancel(self, attr):
        job = getattr(self,attr)
        if job is not None:
            self.after_cancel(job)
            setattr(self,attr,None)

    def toggle_uid(self):
        if self._revealed:
            self.hide_uid()
            return True
        return self.show_uid()

    def show_uid(self):
        if self._closed or not self._can_reveal:
            return False
        self.hide_uid()
        try:
            if self._authorize().role != SUPER_ADMIN:
                self.note.configure(text="카드 UID 원문 조회 권한이 없습니다.")
                return False
            # Service enforces role and branch again; the returned raw DTO is not retained.
            result = self._loader(self.event_id,reveal_uid=True)
            value = privileged_uid_text(result)
            if value is None:
                return False
        except AuthError:
            self.destroy()
            return False
        except AttendanceQueryError as exc:
            self.note.configure(text=str(exc))
            return False
        if self._closed:
            return False
        self.uid_label.configure(text=value)
        self.note.configure(text="15초 후 또는 창 포커스 해제 시 자동으로 숨겨집니다.")
        self._revealed = True
        self.reveal_button.configure(text="UID 원문 숨기기")
        self._uid_job = self.after(15000,self.hide_uid)
        return True

    def hide_uid(self):
        if self._closed:
            return
        self._cancel("_uid_job")
        self.uid_label.configure(text="")
        self._revealed = False
        if self.reveal_button is not None:
            self.reveal_button.configure(text="UID 원문 보기")
            self.note.configure(text="UID 원문은 최고 관리자만 15초간 조회할 수 있습니다.")

    def _schedule_focus_check(self, _event):
        if not self._closed and self._revealed:
            self._cancel("_focus_job")
            self._focus_job = self.after_idle(self._check_focus)

    def _check_focus(self):
        self._focus_job = None
        if not self._closed:
            focused = self.focus_get()
            if focused is None or focused.winfo_toplevel() is not self:
                self.hide_uid()

    def destroy(self):
        if self._closed:
            return
        self.hide_uid()
        self._cancel("_focus_job")
        self._closed = True
        try:
            super().destroy()
        finally:
            self._on_close(self)


class AttendanceEventsPanel(tk.Frame):
    def __init__(self, parent, theme, *, query_loader, detail_loader, authorize, can_reveal, today):
        super().__init__(parent,bg=BG)
        self.theme,self.query_loader,self.detail_loader = theme,query_loader,detail_loader
        self.authorize,self.can_reveal,self.today = authorize,can_reveal,today
        self._visible=False
        self._dirty=True
        self._syncing=False
        self._scope_id=None
        self._employee_id=None
        self._rows={}
        self._page=None
        self._query=AttendanceEventCriteria(limit=PAGE_SIZE)
        self.detail_dialog=None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(3,weight=1)
        self.scope_bar=tk.Frame(self,bg=BG)
        self.scope_bar.grid(row=0,column=0,sticky="ew")
        self.scope_label=label(self.scope_bar,theme,"",font="small")
        self.scope_label.pack(side="left",fill="x",expand=True)
        self.scope_button=button(self.scope_bar,"범위 해제",self.clear_scope,variant="secondary")
        self.scope_button.pack(side="right")
        self.scope_bar.grid_remove()

        filters=panel(self)
        filters.grid(row=1,column=0,sticky="ew")
        filters.columnconfigure(0,weight=1)
        dates=tk.Frame(filters,bg=WHITE)
        dates.grid(row=0,column=0,sticky="ew",padx=8,pady=(6,2))
        for c in (1,3):
            dates.columnconfigure(c,weight=1,uniform="dates")
        self.start=tk.StringVar(self,today().isoformat())
        self.end=tk.StringVar(self,today().isoformat())
        label(dates,theme,"태그 날짜",bg=WHITE,font="small").grid(row=0,column=0,padx=(0,6))
        self.start_picker=DatePicker(dates,theme,self.start,title="태그 시작일",
                                    before_open=self._open_calendar,max_date=today,today=today)
        self.end_picker=DatePicker(dates,theme,self.end,title="태그 종료일",
                                  before_open=self._open_calendar,max_date=today,today=today)
        self.start_picker.grid(row=0,column=1,sticky="ew")
        label(dates,theme,"~",bg=WHITE).grid(row=0,column=2,padx=5)
        self.end_picker.grid(row=0,column=3,sticky="ew")
        button(dates,"전체 기간",self.all_dates,variant="secondary").grid(row=0,column=4,padx=(5,0))
        fields=tk.Frame(filters,bg=WHITE)
        fields.grid(row=1,column=0,sticky="ew",padx=8)
        for c in (1,3):
            fields.columnconfigure(c,weight=1,uniform="fields")
        self._vars={}
        self._widgets={}
        fieldspec=(
            ("outcome","처리 결과",OUTCOME_FILTERS,"전체 예외"),
            ("reason","처리 사유",REASON_FILTERS,"전체"),
            ("keyword","직원명 / 사번",None,""),
            ("workplace","소속 지점",WORKPLACE_FILTERS,"전체"),
            ("clock","시각 신뢰",CLOCK_FILTERS,"전체"),
            ("review","검토 이력",REVIEW_FILTERS,"전체"),
            ("source","입력 유형",SOURCE_FILTERS,"전체"),
        )
        for index,(key,title,options,default) in enumerate(fieldspec):
            row,col=divmod(index,2)
            col*=2
            var=tk.StringVar(self,default)
            self._vars[key]=var
            widget=(entry(fields,theme,textvariable=var,width=14) if options is None
                    else combobox(fields,theme,values=tuple(options),textvariable=var,width=14))
            self._widgets[key]=widget
            label(fields,theme,title,bg=WHITE,font="small").grid(row=row,column=col,sticky="w",padx=(8 if col else 0,5),pady=2)
            widget.grid(row=row,column=col+1,sticky="ew",pady=2)
            var.trace_add("write",self._changed)
            if options is None:
                widget.bind("<Return>",self._enter)
        actions=tk.Frame(filters,bg=WHITE)
        actions.grid(row=2,column=0,sticky="ew",padx=8,pady=5)
        label(actions,theme,"태그일 기준 (KST) · UID 마스킹",bg=WHITE,font="small",fg=MUTED).pack(side="left")
        button(actions,"초기화",self.reset,variant="secondary").pack(side="right")
        button(actions,"조회 / 새로고침",self.refresh).pack(side="right",padx=5)

        bar=tk.Frame(self,bg=BG)
        bar.grid(row=2,column=0,sticky="ew",pady=5)
        self.result_label=label(bar,theme,"",font="small",fg=MUTED)
        self.result_label.pack(side="left",fill="x",expand=True)
        self.next_button=button(bar,"다음 ›",lambda:self.turn_page(1),variant="secondary")
        self.next_button.pack(side="right")
        self.page_label=label(bar,theme,"",font="small",fg=MUTED)
        self.page_label.pack(side="right",padx=5)
        self.prev_button=button(bar,"‹ 이전",lambda:self.turn_page(-1),variant="secondary")
        self.prev_button.pack(side="right")
        self.detail_button=button(bar,"이벤트 상세",self.open_detail,variant="secondary")
        self.detail_button.pack(side="right",padx=5)
        self.table=DataTable(self,EVENT_COLUMNS,height=6)
        self.table.configure(width=500,height=150)
        self.table.grid_propagate(False)
        self.table.grid(row=3,column=0,sticky="nsew")
        for key,(fg,bg) in EVENT_COLORS.items():
            self.table.tree.tag_configure(key,foreground=fg,background=bg)
        self.table.tree.bind("<<TreeviewSelect>>",self._selection_changed)
        self.table.tree.bind("<Double-1>",self._double_click)
        self.start.trace_add("write",self._changed)
        self.end.trace_add("write",self._changed)
        self._headings()
        self._clear()
        
    def _enter(self,_event):
        self.refresh()
        return "break"

    def _set_result(self,message,error=False):
        self.result_label.configure(text=message,fg=DANGER if error else MUTED)

    def _headings(self):
        for col in EVENT_COLUMNS:
            caption=col.title
            if col.key==self._query.sort_by:
                caption+=" ▼" if self._query.descending else " ▲"
            opts={"text":caption}
            if col.key in SORTABLE_EVENTS:
                opts["command"]=lambda key=col.key:self.sort_by(key)
            self.table.tree.heading(col.key,**opts)

    def _close_detail(self):
        dialog=self.detail_dialog
        self.detail_dialog=None
        if dialog is not None:
            dialog.destroy()

    def _detail_closed(self,dialog):
        if self.detail_dialog is dialog:
            self.detail_dialog=None

    def _clear(self):
        self._close_detail()
        self._page=None
        self._rows.clear()
        self.table.set_rows(())
        for widget in (self.prev_button,self.next_button,self.detail_button):
            widget.state(["disabled"])
        self.page_label.configure(text="")

    def _changed(self,*_args):
        if not self._syncing and self._visible:
            self._dirty=True
            self._clear()
            self._set_result("검색 조건 변경 · 조회 버튼으로 적용")

    def _close_calendars(self):
        self.start_picker.close()
        self.end_picker.close()

    def _open_calendar(self,picker):
        if not self._visible:
            return False
        try:
            self.authorize()
        except AuthError:
            return False
        for widget in (self.start_picker,self.end_picker):
            if widget is not picker:
                widget.close()
        self._close_detail()
        return True

    def _invalid(self,field=None):
        for key,w in (("keyword",self._widgets["keyword"]),("workplace_code",self._widgets["workplace"]),
                      ("outcome",self._widgets["outcome"]),("reason",self._widgets["reason"]),
                      ("clock_quality",self._widgets["clock"]),("has_review",self._widgets["review"]),
                      ("input_source",self._widgets["source"]),("start_date",self.start_picker.field),
                      ("end_date",self.end_picker.field)):
            set_invalid(w,key==field)

    def refresh(self):
        if not self._visible:
            return False
        self._close_calendars()
        self._invalid()
        try:
            criteria=event_criteria(**{k:v.get() for k,v in self._vars.items()},
                start=self.start.get(),end=self.end.get(),record_id=self._scope_id,
                employee_id=self._event_employee_id(),
                sort_by=self._query.sort_by,descending=self._query.descending,today=self.today())
        except AttendanceQueryError as exc:
            self._clear()
            self._dirty=True
            self._invalid(getattr(exc,"field",None))
            self._set_result(str(exc),True)
            return False
        return self._load(criteria)

    def _load(self,criteria):
        if not self._visible:
            return False
        self._dirty=True
        self._clear()
        try:
            applied,page=fetch_page(self.query_loader,criteria)
        except (AuthError,AttendanceQueryError) as exc:
            self._set_result(str(exc),True)
            return False
        if not self._visible:
            return False
        self._query,self._page=applied,page
        self._rows={"evt:"+event.event_id:event for event in page.items}
        self.table.set_rows((iid,event_values(event)) for iid,event in self._rows.items())
        for iid,event in self._rows.items():
            self.table.tree.item(iid,tags=(event_tag(event),))
        self._headings()
        self._dirty=False
        self._set_result(page_text(page))
        self.page_label.configure(text=f"{applied.offset//applied.limit+1}/{max(1,(page.total+applied.limit-1)//applied.limit)}")
        self.prev_button.state(["!disabled" if applied.offset else "disabled"])
        self.next_button.state(["!disabled" if applied.offset+applied.limit<page.total else "disabled"])
        self.table.tree.yview_moveto(0)
        self._selection_changed()
        return True

    def turn_page(self,direction):
        if not self._visible or self._dirty or self._page is None:
            return False
        target=page_criteria(self._query,self._page.total,direction)
        return False if target is None else self._load(target)

    def sort_by(self,key):
        if not self._visible or self._dirty or self._page is None or key not in SORTABLE_EVENTS:
            return False
        return self._load(sort_events(self._query,key))

    def _selected(self):
        ids=self.table.selected_ids()
        return self._rows.get(ids[0]) if self._visible and not self._dirty and len(ids)==1 else None

    def _selection_changed(self,_event=None):
        row=self._selected()
        self.detail_button.state(["!disabled" if row else "disabled"])
        if self.detail_dialog is not None and (row is None or row.event_id!=self.detail_dialog.event_id):
            self._close_detail()

    def _double_click(self,event):
        if self.table.tree.identify_region(event.x,event.y) not in ("cell","tree"):
            return
        iid=self.table.tree.identify_row(event.y)
        if iid in self._rows:
            self.table.tree.selection_set(iid)
            self.open_detail()

    def open_detail(self):
        row=self._selected()
        if row is None:
            return False
        self._close_detail()
        try:
            detail=self.detail_loader(row.event_id)
        except (AuthError,AttendanceQueryError) as exc:
            self._clear()
            self._dirty=True
            self._set_result(str(exc),True)
            return False
        if not self._visible:
            return False
        self.detail_dialog=EventDetailDialog(self,self.theme,detail,detail_loader=self.detail_loader,
            authorize=self.authorize,can_reveal=self.can_reveal,on_close=self._detail_closed)
        return True

    def _event_employee_id(self):
        # Explicit record evidence may have no historical assignment, so the
        # selected record (already owned by the fixed employee) takes precedence.
        return None if self._scope_id is not None else self.__dict__.get("_employee_id")

    def _defaults(self):
        self._syncing=True
        try:
            for key,var in self._vars.items():
                var.set("" if key=="keyword" else "전체")
            scoped = self._scope_id is not None or self._event_employee_id() is not None
            self._vars["outcome"].set("전체 이벤트" if scoped else "전체 예외")
            day="" if scoped else self.today().isoformat()
            self.start.set(day)
            self.end.set(day)
            self._query=AttendanceEventCriteria(limit=PAGE_SIZE,record_id=self._scope_id,
                                                employee_id=self._event_employee_id())
        finally:
            self._syncing=False
        self._dirty=True
        self._clear()
        self._headings()

    def set_employee_scope(self,employee_id):
        self._employee_id=employee_id
        self._scope_id=None
        self.scope_bar.grid_remove()
        self.scope_label.configure(text="")
        self._close_calendars()
        self._defaults()

    def set_scope(self,record_id,caption):
        self._scope_id=record_id
        self.scope_label.configure(text="관련 근무 기록: "+caption)
        self.scope_bar.grid()
        self._defaults()

    def clear_scope(self):
        self._scope_id=None
        self.scope_bar.grid_remove()
        self.scope_label.configure(text="")
        self._defaults()
        return self.refresh() if self._visible else True

    def reset(self):
        if not self._visible:
            return False
        self._defaults()
        return self.refresh()

    def all_dates(self):
        if not self._visible:
            return False
        self.start.set("")
        self.end.set("")
        return self.refresh()

    def on_show(self):
        self._visible=True
        return self.refresh()

    def on_hide(self):
        self._visible=False
        self._close_calendars()
        self._clear()
        self._dirty=True
        self._set_result("")

    def on_close(self):
        self.on_hide()
        self._employee_id=None
        self._scope_id=None
        self.scope_bar.grid_remove()
        self.scope_label.configure(text="")
        self._defaults()
