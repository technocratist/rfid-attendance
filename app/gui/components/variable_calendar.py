"""Scrollable-form-friendly calendar with an independent draft per selected date."""
import tkinter as tk
from tkinter import ttk
from datetime import date
from app.gui.components import label, panel, button, checkbutton, entry
from app.gui.styles import WHITE, BLUE, MUTED, INK, DANGER, SUCCESS
from app.gui.variable_schedule_draft import EMPTY_CLOCKS, VariableDraft, in_period, month_cells, valid_period
from app.infrastructure.system_clock import today_kst
from app.models.employment_term import EmploymentTermValidationError
from app.models.contract_schedule import clock_label
from app.services.variable_schedule_policy import parse_shift

DAY_BG = "#F1F3F6"
WORK_BG = "#DCEFE3"
WARN_BG = "#FFF1D3"


def friendly_duration(seconds):
    hours,rem=divmod(seconds,3600)
    return f"{hours}시간 {rem//60}분"


class VariableCalendar(tk.Frame):
    def __init__(self,parent,theme,*,original_shifts,period,mode):
        super().__init__(parent,bg=WHITE,highlightthickness=1,highlightbackground="#DCE3ED")
        self.theme,self.period,self.mode=theme,period,mode
        self.draft=VariableDraft(original_shifts)
        bounds=self.period()
        anchor=date.fromisoformat(bounds[0]) if bounds else today_kst()
        self.year,self.month=anchor.year,anchor.month
        self.selected=None
        self.loading=False
        self.columnconfigure(0,weight=1)
        title=tk.Frame(self,bg=WHITE)
        title.grid(row=0,column=0,sticky="ew",padx=10,pady=(10,6))
        label(title,theme,"직원 근무 일정",font="section",bg=WHITE).pack(side="left")
        label(title,theme,"변동근무",font="small",fg=BLUE,bg="#EAF1FF",padx=8,pady=3).pack(side="right")
        nav=tk.Frame(self,bg=WHITE)
        nav.grid(row=1,column=0,sticky="ew",padx=10)
        nav.columnconfigure(1,weight=1)
        self.prev=button(nav,"‹",lambda:self.move(-1),variant="secondary",width=3)
        self.prev.grid(row=0,column=0,sticky="w")
        self.month_title=label(nav,theme,"",font="section",bg=WHITE)
        self.month_title.configure(anchor="center")
        self.month_title.grid(row=0,column=1,sticky="ew")
        self.next=button(nav,"›",lambda:self.move(1),variant="secondary",width=3)
        self.next.grid(row=0,column=2,sticky="e")
        grid=tk.Frame(self,bg=WHITE)
        grid.grid(row=2,column=0,sticky="ew",padx=10,pady=(7,3))
        self.cells=[]
        for i,name in enumerate(("일","월","화","수","목","금","토")):
            grid.columnconfigure(i,weight=1,uniform="weekday")
            w=label(grid,theme,name,font="small",fg=MUTED,bg=WHITE)
            w.configure(anchor="center")
            w.grid(row=0,column=i,sticky="ew",pady=(0,4))
        for i in range(42):
            w=tk.Button(grid,text="",font=theme.fonts["body"],relief="flat",bd=0,
                        highlightthickness=1,highlightbackground="#D0D6DF",highlightcolor=BLUE,
                        bg=DAY_BG,fg=INK,activebackground="#EAF1FF",activeforeground=INK,
                        disabledforeground="#9AA5B3",height=2,width=3,takefocus=True)
            w.grid(row=i//7+1,column=i%7,sticky="nsew",padx=2,pady=2)
            self.cells.append(w)
        footer=tk.Frame(self,bg=WHITE)
        footer.grid(row=3,column=0,sticky="ew",padx=10,pady=(5,6))
        label(footer,theme,"● 예정 근무일",font="small",fg=SUCCESS,bg=WHITE).pack(side="left")
        self.count_label=label(footer,theme,"",font="small",fg=MUTED,bg=WHITE)
        self.count_label.pack(side="right")
        self.month_hours=label(self,theme,"",font="body",fg=SUCCESS,bg=WHITE)
        self.month_hours.grid(row=4,column=0,sticky="w",padx=10,pady=(0,5))
        ttk.Separator(self,orient="horizontal").grid(row=5,column=0,sticky="ew",padx=10,pady=4)
        editor=tk.Frame(self,bg=WHITE)
        editor.grid(row=6,column=0,sticky="ew",padx=10,pady=(5,10))
        editor.columnconfigure(0,weight=1,uniform="time")
        editor.columnconfigure(2,weight=1,uniform="time")
        self.selected_label=label(editor,theme,"날짜 선택",font="section",bg=WHITE)
        self.selected_label.grid(row=0,column=0,columnspan=3,sticky="w",pady=(2,5))
        self.enabled=tk.BooleanVar(self,value=False)
        self.toggle=checkbutton(editor,"근무일 지정",variable=self.enabled)
        self.toggle.grid(row=1,column=0,columnspan=3,sticky="w",pady=(0,5))
        self.clock_vars=[tk.StringVar(self) for _ in range(4)]
        self.entries=[]
        for row,caption,offset in ((2,"근무 시간 (HH:MM)",0),(4,"휴게 시간 (HH:MM)",2)):
            label(editor,theme,caption,font="small",fg=MUTED,bg=WHITE).grid(row=row,column=0,columnspan=3,sticky="w",pady=(6,3))
            for col,index in ((0,offset),(2,offset+1)):
                w=entry(editor,theme,textvariable=self.clock_vars[index],width=8)
                w.grid(row=row+1,column=col,sticky="ew")
                self.entries.append(w)
            label(editor,theme,"~",bg=WHITE).grid(row=row+1,column=1,padx=4)
        self.preview=label(editor,theme,"",font="small",fg=SUCCESS,bg=WHITE,wraplength=410)
        self.preview.grid(row=6,column=0,columnspan=3,sticky="ew",pady=(5,0))
        self.error=label(editor,theme,"",font="small",fg=DANGER,bg=WHITE,wraplength=410)
        self.error.grid(row=7,column=0,columnspan=3,sticky="ew")
        self.notice=label(editor,theme,"휴게가 없으면 두 칸을 비워두세요. 날짜를 이동해도 입력은 유지됩니다.",font="small",fg=MUTED,bg=WHITE,wraplength=410)
        self.notice.grid(row=8,column=0,columnspan=3,sticky="ew",pady=(4,0))
        for v in (self.enabled,*self.clock_vars):
            v.trace_add("write",self._edit)
        self.refresh()

    def move(self,delta):
        index=self.year*12+self.month-1+delta
        y,m=divmod(index,12)
        if 1970<=y<=9998:
            self.year,self.month=y,m+1
            self.select(None)

    def period_changed(self):
        bounds=self.period()
        if bounds and self.selected is None:
            first=date.fromisoformat(bounds[0])
            current=f"{self.year:04d}-{self.month:02d}"
            if current<bounds[0][:7] or (bounds[1] and current>bounds[1][:7]):
                self.year,self.month=first.year,first.month
        self.refresh()

    def select(self,day):
        self.selected=day
        self.loading=True
        try:
            clocks=self.draft.days.get(day)
            self.enabled.set(clocks is not None)
            for var,value in zip(self.clock_vars,clocks or EMPTY_CLOCKS):
                var.set(value)
        finally:
            self.loading=False
        self.refresh()

    def _edit(self,*_):
        if self.loading or self.selected is None:
            return
        # Out-of-period old drafts can only be cleared, never newly enabled.
        if self.enabled.get() and (in_period(self.selected,self.period()) or self.selected in self.draft.days):
            self.draft.set(self.selected,tuple(v.get() for v in self.clock_vars))
        elif not self.enabled.get():
            self.draft.set(self.selected,None)
        self.refresh()

    def refresh(self):
        period=self.period()
        self.month_title.configure(text=f"{self.year}년 {self.month}월")
        self.prev.state(["disabled" if (self.year,self.month)==(1970,1) else "!disabled"])
        self.next.state(["disabled" if (self.year,self.month)==(9998,12) else "!disabled"])
        for w,n in zip(self.cells,month_cells(self.year,self.month)):
            if not n:
                w.grid_remove()
                continue
            w.grid()
            day=f"{self.year:04d}-{self.month:02d}-{n:02d}"
            designated=day in self.draft.days
            permitted=in_period(day,period)
            bg=WORK_BG if designated and permitted else DAY_BG
            message="근무" if designated else ""
            if designated:
                try:
                    parse_shift(day,*self.draft.days[day])
                except EmploymentTermValidationError:
                    bg,message=WARN_BG,"입력 필요"
                if not permitted:
                    bg,message=WARN_BG,"기간 밖"
            w.configure(text=f"{n}\n{message}",bg=bg,fg=SUCCESS if designated else INK,
                        activebackground=bg,highlightbackground=BLUE if day==self.selected else "#D0D6DF",
                        highlightthickness=2 if day==self.selected else 1,
                        state="normal" if permitted or designated else "disabled",
                        command=lambda day=day:self.select(day))
        count,total,invalid=self.draft.month_totals(self.year,self.month,period)
        self.count_label.configure(text=f"월간 근무일수 {count}일")
        self.month_hours.configure(text=f"월 순근로시간 {friendly_duration(total)}" if total is not None else f"월 순근로시간 — (미완성 {invalid}일)")
        day=self.selected
        self.selected_label.configure(text=(day.replace("-",".")+" 근무 일정") if day else "날짜를 선택하세요.")
        if day and (in_period(day,period) or day in self.draft.days):
            self.toggle.state(["!disabled"])
        else:
            self.toggle.state(["disabled"])
        edit=bool(day and in_period(day,period) and self.enabled.get())
        for widget in self.entries:
            widget.state(["!disabled" if edit else "disabled"])
        self.preview.configure(text="")
        problem=""
        if period is None:
            problem="유효한 계약 시작일과 마지막 날을 먼저 설정하세요."
        elif day and day in self.draft.days and not in_period(day,period):
            problem="계약 기간 밖 일정입니다. 유지하려면 기간을 수정하거나 지정을 해제하세요."
        elif edit:
            try:
                shift=parse_shift(day,*self.draft.days[day])
                rest = ("휴게 없음" if shift.break_start_minute is None else
                        f"휴게 {clock_label(shift.break_start_minute)} ~ {clock_label(shift.break_end_minute)}")
                self.preview.configure(text=f"{clock_label(shift.work_start_minute)} ~ {clock_label(shift.work_end_minute)} · {rest} · 순 {friendly_duration(shift.net_seconds)}")
            except EmploymentTermValidationError as exc:
                problem=str(exc)
        self.error.configure(text=problem)

    def collect(self):
        return self.draft.collect(self.period(),self.mode())

    def destroy(self):
        for v in (self.enabled,*self.clock_vars):
            for mode,name in v.trace_info():
                v.trace_remove(mode,name)
        super().destroy()
