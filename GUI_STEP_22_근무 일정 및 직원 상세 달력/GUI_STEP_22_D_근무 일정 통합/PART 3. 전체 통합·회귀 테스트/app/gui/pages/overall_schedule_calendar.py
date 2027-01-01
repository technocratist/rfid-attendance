"""Monthly branch schedule and shared date editor entry point."""
import tkinter as tk
from app.gui.schedule_calendar_policy import transfer_lines, split_hours, color_rows
from tkinter import ttk
from app.gui.pages.base import BasePage
from app.gui.components import button, label, panel, entry, combobox, checkbutton
from app.gui.components.table import DataTable, TableColumn
from app.gui.components.staffing_timeline import StaffingTimeline
from app.gui.schedule_calendar_policy import (
    CalendarNavigation, WORKPLACE_LABELS, POSITION_LABELS, DAY_COLORS, parse_month,
    cell_views, counts_text, issue_text, daily_rows, carry_count, duration,
)
from app.gui.styles import BG, WHITE, INK, MUTED, BLUE, DANGER, SUCCESS, BORDER
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.calendar_query import BranchCalendarView, CalendarQueryValidationError
from app.models.work_schedule import WorkScheduleError

COLUMNS=(
    TableColumn("name","직원",90,65),
    TableColumn("code","사번",65,50),
    TableColumn("position","직책",90,65),
    TableColumn("workplace","소속 지점",155,110),
    TableColumn("kind","근무 유형",105,85),
    TableColumn("work","예정 근무 구간",158,120),
    TableColumn("break","휴게 구간",145,100),
    TableColumn("net","순근무",80,65,anchor="e"),
)


class OverallScheduleCalendar(BasePage):
    def __init__(self,parent,theme,spec,navigate,*,query_loader,authorize,today=today_kst,show_filters=True,open_employee=None,edit_operation=None,substitution_operation=None,comparison_loader=None,attendance_factory=None):
        super().__init__(parent,theme,spec,navigate)
        self.query_loader=query_loader
        self.comparison=None
        self.attendance_factory=attendance_factory
        self._drill=None
        self.edit_operation=edit_operation
        self.substitution_operation=substitution_operation
        self.editor=None
        self.open_employee=open_employee
        self.authorize=authorize
        self.today=today
        self.nav=CalendarNavigation.at(today())
        self._visible=False
        self._snapshot=None
        self._wide=None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(2,weight=1)
        self.year=tk.StringVar(self,str(self.nav.year))
        self.month=tk.StringVar(self,f"{self.nav.month:02d}")
        self.workplace=tk.StringVar(self,next(iter(WORKPLACE_LABELS)))
        self.position=tk.StringVar(self,next(iter(POSITION_LABELS)))
        self.keyword=tk.StringVar(self,"")
        self.include_issues=tk.BooleanVar(self,False)
        filters=panel(self)
        self.filters_panel=filters
        filters.grid(row=0,column=0,sticky="ew")
        filters.columnconfigure(0,weight=1)
        nav=tk.Frame(filters,bg=WHITE)
        nav.grid(row=0,column=0,sticky="ew",padx=8,pady=(7,3))
        self.year_entry=entry(nav,theme,textvariable=self.year,width=6)
        self.year_entry.pack(side="left")
        label(nav,theme,"년",bg=WHITE).pack(side="left",padx=(3,5))
        self.month_box=combobox(nav,theme,values=tuple(f"{i:02d}" for i in range(1,13)),
                                textvariable=self.month,width=3)
        self.month_box.pack(side="left")
        label(nav,theme,"월",bg=WHITE).pack(side="left",padx=(3,4))
        self.prev=button(nav,"‹ 이전",lambda:self.move(-1),variant="secondary",width=6)
        self.prev.pack(side="left",padx=(0,4))
        self.next=button(nav,"다음 ›",lambda:self.move(1),variant="secondary",width=6)
        self.next.pack(side="left",padx=(0,4))
        self.today_button=button(nav,"이번 달",self.go_today,variant="secondary")
        self.today_button.pack(side="left")
        self.refresh_button=button(nav,"새로고침",self.go_month,variant="secondary")
        self.refresh_button.pack(side="right")
        self.year_entry.bind("<Return>",lambda _e:self.go_month())
        self.year_entry.bind("<FocusOut>",self._apply_year_on_focus_out,add="+")
        self.month_box.bind("<<ComboboxSelected>>",lambda _e:self.go_month())

        fields=tk.Frame(filters,bg=WHITE)
        fields.grid(row=1,column=0,sticky="ew",padx=8,pady=3)
        fields.columnconfigure(1,weight=2)
        fields.columnconfigure(3,weight=1)
        label(fields,theme,"소속 지점",bg=WHITE).grid(row=0,column=0,sticky="w",padx=(0,5))
        self.workplace_box=combobox(fields,theme,values=tuple(WORKPLACE_LABELS),textvariable=self.workplace,width=20)
        self.workplace_box.grid(row=0,column=1,sticky="ew",padx=(0,10))
        label(fields,theme,"직책",bg=WHITE).grid(row=0,column=2,sticky="w",padx=(0,5))
        self.position_box=combobox(fields,theme,values=tuple(POSITION_LABELS),textvariable=self.position,width=12)
        self.position_box.grid(row=0,column=3,sticky="ew")
        self.workplace_box.bind("<<ComboboxSelected>>",lambda _e:self.go_month())
        self.position_box.bind("<<ComboboxSelected>>",lambda _e:self.go_month())

        search=tk.Frame(filters,bg=WHITE)
        search.grid(row=2,column=0,sticky="ew",padx=8,pady=(3,7))
        search.columnconfigure(1,weight=1)
        label(search,theme,"이름·사번·직책",bg=WHITE).grid(row=0,column=0,sticky="w",padx=(0,5))
        self.search_entry=entry(search,theme,textvariable=self.keyword,width=10)
        self.search_entry.grid(row=0,column=1,sticky="ew",padx=(0,5))
        self.search_entry.bind("<Return>",lambda _e:self.go_month())
        self.search_button=button(search,"검색",self.go_month)
        self.search_button.grid(row=0,column=2,padx=(0,4))
        self.reset_button=button(search,"초기화",self.reset_filters,variant="secondary")
        self.reset_button.grid(row=0,column=3)

        if not show_filters:
            fields.grid_remove()
            search.grid_remove()

        self.message=label(self,theme,"",font="small",fg=MUTED)
        self.message.grid(row=1,column=0,sticky="ew",pady=4)

        # Outer scrollbar keeps both calendar and selected date accessible on
        # small windows; wide windows display the two cards side by side.
        body=tk.Frame(self,bg=BG)
        body.grid(row=2,column=0,sticky="nsew")
        body.columnconfigure(0,weight=1)
        body.rowconfigure(0,weight=1)
        self.scroller=tk.Canvas(body,bg=BG,highlightthickness=0,bd=0,width=1,height=1)
        self.scroller.grid(row=0,column=0,sticky="nsew")
        scroll=ttk.Scrollbar(body,orient="vertical",command=self.scroller.yview,style="Admin.Vertical.TScrollbar")
        scroll.grid(row=0,column=1,sticky="ns")
        self.scroller.configure(yscrollcommand=scroll.set)
        self.content=tk.Frame(self.scroller,bg=BG)
        self.window=self.scroller.create_window((0,0),anchor="nw",window=self.content)
        self.calendar_card=panel(self.content)
        self.detail_card=panel(self.content)
        self._build_calendar()
        self._build_detail()
        if edit_operation is not None:
            self.edit_button=button(self.detail_card,"일정 설정",self.open_editor,variant="primary")
            self.edit_button.grid(row=0,column=1,sticky="e",padx=10,pady=4)
            self.day_title.grid_configure(columnspan=1)
        if comparison_loader is not None:
            from app.gui.components.schedule_comparison import ScheduleComparisonPanel
            self.comparison=ScheduleComparisonPanel(self.detail_card,theme,authorize,comparison_loader,
                                                   self.open_attendance if attendance_factory else None)
            self.comparison.grid(row=8,column=0,columnspan=2,sticky="ew",padx=10,pady=7)
            from app.gui.attendance_live_refresh import AttendanceLiveRefresh
            self._live_compare = AttendanceLiveRefresh(self.comparison, self.poll_comparison, 5000)
        self.content.bind("<Configure>",self._content_size,add="+")
        self.scroller.bind("<Configure>",self._resize,add="+")
        for w in (self.scroller,self.content,self.calendar_card,*self.day_buttons):
            w.bind("<MouseWheel>",self._wheel,add="+")
            w.bind("<Button-4>",self._wheel,add="+")
            w.bind("<Button-5>",self._wheel,add="+")
        self._layout(False)
        self._clear()
        self._traces=[(v,v.trace_add("write",self._criteria_changed)) for v in
                      (self.year,self.month,self.workplace,self.position,self.keyword)]

    def open_attendance(self,record):
        if not self._visible or self._drill or not self.attendance_factory:
            return False
        if not self.comparison.selected() or record not in self.comparison.selected().records:
            return False
        frame=tk.Frame(self,bg=BG)
        try:
            page=self.attendance_factory(frame,record)
        except Exception:
            frame.destroy()
            self.message.configure(text="출퇴근 기록을 열 수 없습니다. 세션과 직원 정보를 확인하세요.",fg=DANGER)
            return False
        button(frame,"‹ 근무 달력으로 돌아가기",self.back_from_attendance,variant="secondary").pack(anchor="w",pady=4)
        page.pack(fill="both",expand=True)
        hidden=self.grid_slaves()
        for widget in hidden:widget.grid_remove()
        self._drill=(frame,page,hidden)
        frame.grid(row=0,column=0,rowspan=3,sticky="nsew")
        try:
            return page.open_comparison_record(record)
        except Exception:
            self.close_attendance()
            self.message.configure(text="출퇴근 기록 조회에 실패했습니다.",fg=DANGER)
            return False

    def close_attendance(self):
        if self.__dict__.get("_drill"):
            frame,page,hidden=self._drill
            self._drill=None
            page.on_close()
            frame.destroy()
            for widget in hidden:widget.grid()

    def back_from_attendance(self):
        self.close_attendance()
        if self._visible:self.refresh()

    def open_editor(self):
        if not self._visible or self._snapshot is None or self.edit_operation is None or self.editor is not None:
            return False
        try:
            self.authorize()
        except AuthError:
            return False
        from app.gui.components.schedule_editor import ScheduleEditorDialog
        people=tuple(item.employee for item in self._snapshot.employees)
        if not people:
            self.message.configure(text="조회 조건에 해당하는 직원이 없습니다.",fg=DANGER)
            return False
        selected=self.__dict__.get("employee_id") or self._selected_employee_id()
        # Never silently choose the first employee of an unselected roster.
        dialog=ScheduleEditorDialog(self,self.theme,self.edit_operation,
                                    self.nav.selected_date.isoformat(),people,selected,
                                    substitution_operation=self.__dict__.get("substitution_operation"))
        self.editor=dialog
        try:
            if selected is not None or len(people)==1:
                dialog.reload()
                if self.editor is None or not dialog.winfo_exists():return False
            else:
                dialog.picker.set("")
                dialog.choose()
                dialog.notice.configure(text="일정을 변경할 직원을 선택하세요.")
                dialog._default_focus=dialog.picker
            if not dialog.show():return False
        finally:
            self.editor=None
        if self._visible and not self.refresh():
            self.message.configure(text="저장은 완료됐습니다. 달력을 다시 조회하세요.",fg=DANGER)
        return True

    def _criteria_changed(self,*_):
        if self._visible:
            self._clear()
            self.message.configure(text="조회 조건 변경 · 입력을 확정하거나 새로고침하세요.",fg=MUTED)

    def destroy(self):
        self._visible=False
        for v,token in getattr(self,"_traces",()):
            v.trace_remove("write",token)
        self._traces=[]
        super().destroy()

    def _build_calendar(self):
        card=self.calendar_card
        card.columnconfigure(0,weight=1)
        self.month_title=label(card,self.theme,"",font="card",bg=WHITE)
        self.month_title.grid(row=0,column=0,sticky="w",padx=10,pady=(9,3))
        self.month_totals=label(card,self.theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=480)
        self.month_totals.grid(row=1,column=0,sticky="ew",padx=10,pady=(0,7))
        grid=tk.Frame(card,bg=WHITE)
        grid.grid(row=2,column=0,sticky="ew",padx=7)
        self.day_buttons=[]
        for i,name in enumerate(("일","월","화","수","목","금","토")):
            grid.columnconfigure(i,weight=1,uniform="calendar_day")
            w=label(grid,self.theme,name,font="small",bg=WHITE,
                    fg=DANGER if i==0 else BLUE if i==6 else MUTED)
            w.configure(anchor="center")
            w.grid(row=0,column=i,sticky="ew",pady=(0,4))
        for i in range(42):
            w=tk.Button(grid,text="",command=lambda i=i:self._select_slot(i),
                        font=self.theme.fonts["body"],bg=DAY_COLORS["empty"],fg=INK,
                        activebackground="#DCEAFF",activeforeground=INK,relief="flat",
                        height=4,width=4,bd=0,highlightthickness=1,
                        highlightbackground=BORDER,highlightcolor=BLUE,
                        disabledforeground=MUTED,justify="center",takefocus=True)
            w.grid(row=i//7+1,column=i%7,sticky="nsew",padx=2,pady=2)
            self.day_buttons.append(w)
        label(card,self.theme,self._calendar_hint(),font="small",bg=WHITE,fg=MUTED).grid(
            row=3,column=0,sticky="w",padx=10,pady=(7,3))
        # Status labels are useful without relying on color alone.
        legend=tk.Frame(card,bg=WHITE)
        legend.grid(row=4,column=0,sticky="w",padx=10,pady=(0,8))
        for i,(caption,color) in enumerate(self._legend_items()):
            label(legend,self.theme,caption,font="small",bg=color,padx=5,pady=2).grid(row=i//4,column=i%4,padx=(0,5),pady=1,sticky="w")

    def _calendar_hint(self):
        return "정: 정상 · 대: 대타 (추가는 상세에서 확인)"

    def _legend_items(self):
        return tuple((caption,DAY_COLORS[key]) for key,caption in (("work","근무 예정"),("substitute","대타 포함"),("warning","미생성"),("review","검토 필요")))

    def _build_detail(self):
        card=self.detail_card
        card.columnconfigure(0,weight=1)
        self.day_title=label(card,self.theme,"",font="card",bg=WHITE)
        self.day_title.grid(row=0,column=0,sticky="w",padx=10,pady=(9,3))
        self.day_summary=label(card,self.theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=460)
        self.day_summary.grid(row=1,column=0,columnspan=2,sticky="ew",padx=10,pady=(0,4))
        self.day_issues=label(card,self.theme,"",font="small",fg=DANGER,bg=WHITE,wraplength=460)
        self.day_issues.grid(row=2,column=0,columnspan=2,sticky="ew",padx=10,pady=(0,3))
        self._place_timeline("시간대별 근무 타임라인")
        checkbutton(card,"미생성·검토 함께 보기",variable=self.include_issues,
                    command=self._render_selected).grid(row=6,column=0,sticky="w",padx=10,pady=(0,4))
        self.table=DataTable(card,COLUMNS,height=6)
        self.table.grid(row=7,column=0,columnspan=2,sticky="ew",padx=10,pady=(0,8))
        if self.open_employee is not None:
            self.employee_button=button(card,"선택 직원 상세 달력",self.open_selected_employee,variant="secondary")
            self.employee_button.grid(row=6,column=1,sticky="e",padx=10,pady=(0,4))
            self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._employee_button_state(),add="+")
            self.table.tree.bind("<Double-1>",self._double_click_employee,add="+")
            self.table.tree.bind("<Return>",lambda _e:self.open_selected_employee(),add="+")

    def _place_timeline(self, title):
        # Shared grid: summary 0–3, staffing 4–5, list 6–7, comparison 8.
        self.timeline_title=label(self.detail_card,self.theme,title,font="section",bg=WHITE)
        self.timeline_title.grid(row=4,column=0,columnspan=2,sticky="w",padx=10,pady=(2,4))
        self.timeline=StaffingTimeline(self.detail_card,self.theme)
        self.timeline.grid(row=5,column=0,columnspan=2,sticky="ew",padx=10,pady=(0,8))

    def _selected_employee_id(self):
        if not self._visible or self._snapshot is None:return None
        from app.gui.employee_calendar_policy import employee_for_row
        ids=self.table.selected_ids()
        if len(ids)!=1:return None
        return employee_for_row(self._snapshot.days[self.nav.day-1],ids[0])

    def _employee_button_state(self):
        if self.__dict__.get("employee_button") is not None:
            self.employee_button.state(["!disabled" if self._selected_employee_id() else "disabled"])

    def open_selected_employee(self):
        if self.__dict__.get("open_employee") is None:return False
        try:self.authorize()
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        ident=self._selected_employee_id()
        return bool(ident and self.open_employee(ident,self.nav.selected_date))

    def _double_click_employee(self,event):
        if self.table.tree.identify_region(event.x,event.y)!="cell":return False
        iid=self.table.tree.identify_row(event.y)
        if not iid:return False
        self.table.tree.selection_set(iid)
        return self.open_selected_employee()

    def _wheel(self,event):
        if getattr(event,"num",None)==4:delta=-1
        elif getattr(event,"num",None)==5:delta=1
        else:
            d=getattr(event,"delta",0)
            delta=-1 if d>0 else 1 if d<0 else 0
        if delta:
            self.scroller.yview_scroll(delta,"units")
            return "break"

    def _content_size(self,event=None):
        self.scroller.configure(scrollregion=self.scroller.bbox("all"))

    def _resize(self,event):
        self.scroller.itemconfigure(self.window,width=max(1,event.width))
        self._layout(event.width>=1220)

    def _layout(self,wide):
        if self._wide==wide:return
        self._wide=wide
        self.calendar_card.grid_forget()
        self.detail_card.grid_forget()
        self.content.columnconfigure(0,weight=1,uniform="schedule" if wide else "")
        self.content.columnconfigure(1,weight=1 if wide else 0,uniform="schedule" if wide else "")
        self.calendar_card.grid(row=0,column=0,sticky="new",padx=(0,5) if wide else 0,pady=(0,8))
        self.detail_card.grid(row=0 if wide else 1,column=1 if wide else 0,
                              sticky="new",padx=(5,0) if wide else 0,pady=(0,8))
        self._content_size()

    def _set_month_controls(self):
        self.year.set(str(self.nav.year))
        self.month.set(f"{self.nav.month:02d}")
        self.prev.state(["disabled" if (self.nav.year,self.nav.month)==(1970,1) else "!disabled"])
        self.next.state(["disabled" if (self.nav.year,self.nav.month)==(9998,12) else "!disabled"])

    def _render_cells(self):
        self.month_title.configure(text=f"{self.nav.year}년 {self.nav.month}월 예정 근무")
        self._cells=cell_views(self.nav,self._snapshot,self.today())
        for w,value in zip(self.day_buttons,self._cells):
            w.configure(text=value.text,
                        bg=DAY_COLORS["selected" if value.selected else value.tone],
                        highlightbackground=BLUE if value.selected or value.today else BORDER,
                        state="normal" if self._snapshot is not None and value.number else "disabled")
        if self._snapshot is None:
            self.month_totals.configure(text="—")
        else:
            s=self._snapshot.statistics
            self.month_totals.configure(text=f"예정 직원 {s.employee_count}명 · 근무일(인일) {s.work_day_count}일 · 순근무 {duration(s.net_seconds)}\n"
                                             +counts_text(s)+"\n"+split_hours(s))

    def _clear(self):
        if self.__dict__.get("comparison") is not None:self.comparison.clear()
        self._snapshot=None
        self._render_cells()
        self.day_title.configure(text=self.nav.selected_date.isoformat()+" 근무 상세")
        self.day_summary.configure(text="—")
        self.day_issues.configure(text="")
        self.table.set_rows(())
        self.timeline.clear()
        self._employee_button_state()

    def _error(self,message):
        self._clear()
        self.message.configure(text=message,fg=DANGER)

    def refresh(self):
        if not self._visible:return False
        self._clear()
        try:
            self.authorize()
            query=self.nav.criteria(self.workplace.get(),self.position.get(),self.keyword.get())
            result=self.query_loader(query)
            self.authorize()
            if not isinstance(result,BranchCalendarView) or (result.year,result.month)!=(query.year,query.month):
                raise CalendarQueryValidationError("조회 월이 일치하지 않습니다. 다시 조회하세요.")
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        except WorkScheduleError as exc:
            self._error(str(exc))
            return False
        except Exception:
            self._error("근무 일정을 조회할 수 없습니다. 다시 시도하세요.")
            return False
        if not self._visible:return False
        self._snapshot=result
        if self.__dict__.get("comparison") is not None:self.comparison.load(query)
        self._render_cells()
        self.message.configure(text=f"조회 대상 {len(result.employees)}명 · 로그인 지점 내 예정 일정 · 날짜별 인원은 근무 시작일 기준",fg=MUTED)
        return self._render_selected()

    def _select_slot(self,index):
        if not self._visible or self._snapshot is None:return False
        try:
            self.authorize()
            number=self._cells[index].number
            if not number:return False
            self.nav.select_day(number)
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        self._render_cells()
        result=self._render_selected()
        # A new date should bring the staffing graph back into view.
        if result and self._wide:
            self.scroller.yview_moveto(0)
        elif result:
            self.content.update_idletasks()
            height=max(1,self.content.winfo_height())
            self.scroller.yview_moveto(self.detail_card.winfo_y()/height)
        return result

    def _render_selected(self):
        if not self._visible or self._snapshot is None:return False
        try:self.authorize()
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        day=self._snapshot.days[self.nav.day-1]
        s=day.statistics
        self.day_title.configure(text=f"{self.nav.year}년 {self.nav.month}월 {self.nav.day}일 근무 상세")
        notes = transfer_lines(day)
        self.day_summary.configure(text=f"예정 {s.employee_count}명 · {counts_text(s)}\n"
                                        f"체류 {duration(s.gross_seconds)} / 휴게 {duration(s.break_seconds)} / 순근무 {duration(s.net_seconds)}\n"
                                        f"전일 이월 {carry_count(day)}명 (아래 명부·타임라인 포함, 위 집계 제외)\n"
                                        +split_hours(s)+("\n"+notes if notes else ""))
        issues=issue_text(s)
        if s.unknown_break_shift_count:
            issues+=(" · " if issues else "")+f"휴게 검토 {s.unknown_break_shift_count}건"
        self.day_issues.configure(text=issues or "미생성·검토·미지정 없음",fg=DANGER if issues else MUTED)
        self.table.set_rows(daily_rows(day,include_issues=self.include_issues.get()))
        color_rows(self.table,day)
        self.timeline.set_day(day)
        if self.__dict__.get("comparison") is not None:self.comparison.show_day(self.nav.selected_date)
        self._employee_button_state()
        return True

    def _change(self,action):
        if not self._visible:return False
        try:
            self.authorize()
            action()
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        except CalendarQueryValidationError as exc:
            self._error(str(exc))
            return False
        self._set_month_controls()
        self.scroller.yview_moveto(0)
        return self.refresh()

    def move(self,offset):
        def action():
            year,month=parse_month(self.year.get(),self.month.get())
            # Compute and validate the whole transition before changing nav.
            target=CalendarNavigation(self.nav.year,self.nav.month,self.nav.day)
            target.select_month(year,month)
            target.move(offset)
            self.nav.year,self.nav.month,self.nav.day=target.year,target.month,target.day
        return self._change(action)

    def _apply_year_on_focus_out(self,_event=None):
        # The year field no longer requires a separate Go button. Avoid
        # unnecessary queries when keyboard focus leaves an unchanged year.
        if not self._visible or self.year.get()==str(self.nav.year):
            return False
        return self.go_month()

    def go_month(self):
        return self._change(lambda:self.nav.select_month(*parse_month(self.year.get(),self.month.get())))

    def go_today(self):
        return self._change(lambda:self.nav.today(self.today()))

    def reset_filters(self):
        if not self._visible:return False
        self.workplace.set(next(iter(WORKPLACE_LABELS)))
        self.position.set(next(iter(POSITION_LABELS)))
        self.keyword.set("")
        self.include_issues.set(False)
        self._set_month_controls()
        return self.refresh()

    def poll_comparison(self):
        panel = self.comparison
        if (not self._visible or self._snapshot is None or self._drill or
                self.editor is not None or not self.winfo_viewable() or panel.view is None):
            return
        previous = panel.view
        try:
            self.authorize()
            current = panel.loader(previous.criteria)
            self.authorize()
            if current.criteria != previous.criteria:
                raise ValueError("unexpected comparison scope")
        except AuthError:
            self._live_compare.stop()
            self._error("관리자 세션이 종료되었습니다.")
            return
        except Exception:
            panel.clear()
            panel.status.configure(text="자동 조회 실패 · 새로고침하세요.", fg=DANGER)
            return
        if previous.rows == current.rows and previous.statistics == current.statistics:
            return
        # Preserve the active RFID session, or the planned shift before its first scan.
        row = panel.selected()
        index = panel.picker.current()
        panel.preferred = (row.records[index].record_id
                           if row and 0 <= index < len(row.records) else None)
        panel.preferred_plan = row.schedules[0].schedule_id if row and row.schedules else None
        panel.view = current
        panel.show_day(self.nav.selected_date)

    def on_show(self):
        self._visible=True
        self._set_month_controls()
        self.refresh()

        if self.__dict__.get("_live_compare") is not None:
            self._live_compare.start()

    def on_hide(self):
        if self.__dict__.get("_live_compare") is not None:
            self._live_compare.stop()
        self.close_attendance()
        self._visible=False
        if self.__dict__.get("editor") is not None:self.editor.cancel()
        self._clear()
        self.message.configure(text="")

    def on_close(self):
        self.on_hide()
