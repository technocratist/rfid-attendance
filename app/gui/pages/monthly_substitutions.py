"""Employee roster's monthly, read-only coverage projection."""
import tkinter as tk
from app.gui.components import label,button,entry,combobox,panel
from app.gui.components.table import DataTable,TableColumn
from app.gui.styles import WHITE,BG,MUTED,DANGER,BLUE
from app.gui.comparison_policy import FIELDS,roster_values,roster_page
from app.gui.schedule_calendar_policy import (CalendarNavigation,parse_month,WORKPLACE_LABELS,
                                               POSITION_LABELS)
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.work_schedule import WorkScheduleError
from app.services.calendar_dates import month_bounds

HEADERS=("사번","이름","소속 지점","정상 일수","대타 여부","횟수","일수","예정 순근무","실제 순근무",
         "비교 가능 소계","근무 전","미확정","검토")
WIDTHS=(90,105,185,95,95,70,70,114,114,132,88,88,78)


class MonthlyRoster(tk.Frame):
    def __init__(self,host):
        super().__init__(host,bg=BG)
        self.host=host
        theme=host.theme
        self.nav=CalendarNavigation.at(today_kst())
        self.items=()
        self.key,self.desc,self.page="employee_code",False,0
        self.child=None
        self.wrapper=None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(2,weight=1)
        box=panel(self)
        box.grid(row=0,column=0,sticky="ew")
        def line():
            w=tk.Frame(box,bg=WHITE)
            w.pack(fill="x",padx=8,pady=5)
            return w
        top=line()
        button(top,"기본 정보",host.close_monthly,variant="secondary",width=9).pack(side="left")
        label(top,theme,"월별 대타",font="section",fg=BLUE,bg=WHITE).pack(side="left",padx=12)
        self.year=tk.StringVar(self,str(self.nav.year))
        self.month=tk.StringVar(self,f"{self.nav.month:02}")
        y=entry(top,theme,textvariable=self.year,width=6)
        y.pack(side="left")
        y.bind("<Return>",lambda e:self.refresh())
        label(top,theme,"년",bg=WHITE).pack(side="left",padx=4)
        m=combobox(top,theme,textvariable=self.month,values=tuple(f"{i:02}" for i in range(1,13)),width=4)
        m.pack(side="left")
        m.bind("<<ComboboxSelected>>",lambda e:self.refresh())
        label(top,theme,"월",bg=WHITE).pack(side="left",padx=4)
        for name,n in (("‹ 이전",-1),("다음 ›",1),("이번 달",0)):
            button(top,name,lambda step=n:self.move(step),variant="secondary",width=8).pack(side="left",padx=2)
        filters=line()
        self.site=combobox(filters,theme,values=tuple(WORKPLACE_LABELS),width=21)
        self.role=combobox(filters,theme,values=tuple(POSITION_LABELS),width=11)
        for w in (self.site,self.role):
            w.current(0)
            w.pack(side="left",padx=3)
            w.bind("<<ComboboxSelected>>",lambda e:self.refresh())
        self.keyword=tk.StringVar(self)
        label(filters,theme,"이름·사번·직책",bg=WHITE).pack(side="left",padx=4)
        field=entry(filters,theme,textvariable=self.keyword,width=10)
        field.pack(side="left",fill="x",expand=True)
        field.bind("<Return>",lambda e:self.refresh())
        button(filters,"조회",self.refresh,width=7).pack(side="left",padx=4)
        button(filters,"초기화",self.reset,variant="secondary",width=8).pack(side="left")
        self.message=label(self,theme,font="small",fg=MUTED)
        self.message.grid(row=1,column=0,sticky="ew",pady=7)
        cols=[TableColumn(k,t,w,55,stretch=False) for k,t,w in zip(FIELDS,HEADERS,WIDTHS)]
        self.table=DataTable(self,cols)
        self.table.configure(width=500,height=150)
        self.table.grid_propagate(False)
        self.table.grid(row=2,column=0,sticky="nsew")
        self.table.tree.tag_configure("pending",background="#FFF5DF")
        self.table.tree.tag_configure("covered",background="#EBF4FF")
        self.table.tree.bind("<Double-1>",lambda e:self.open_child("calendar"))
        bottom=tk.Frame(self,bg=BG)
        bottom.grid(row=3,column=0,sticky="ew",pady=5)
        button(bottom,"직원 상세 달력",lambda:self.open_child("calendar")).pack(side="left")
        button(bottom,"대타 이력",lambda:self.open_child("history"),variant="secondary").pack(side="left",padx=6)
        self.next=button(bottom,"다음 ›",lambda:self.render(1),variant="secondary",width=8)
        self.next.pack(side="right")
        self.counter=label(bottom,theme)
        self.counter.pack(side="right",padx=8)
        self.prev=button(bottom,"‹ 이전",lambda:self.render(-1),variant="secondary",width=8)
        self.prev.pack(side="right")
        for var in (self.year,self.month,self.keyword):
            var.trace_add("write",self.invalidate)

        from app.gui.attendance_live_refresh import AttendanceLiveRefresh
        self._query = None
        self._live = AttendanceLiveRefresh(self, self.poll_statistics, 5000)
        self._live.start()

    def poll_statistics(self):
        if self.child is not None or self._query is None or not self.winfo_viewable():
            return
        try:
            self.host.authorize()
            view = self.host.comparison_loader(self._query)
            self.host.authorize()
            if view.criteria != self._query:
                raise ValueError("unexpected roster scope")
        except AuthError:
            self.invalidate()
            self._live.stop()
            return
        except Exception:
            self.invalidate()
            self.message.configure(text="자동 조회 실패 · 다시 조회하세요.",fg=DANGER)
            return
        if view.statistics != self.items:
            self.items = view.statistics
            self.render()

    def invalidate(self,*_):
        self._query = None
        self.items=()
        self.table.set_rows(())
        self.counter.configure(text="")
        self.message.configure(text="조회 조건을 확인하고 조회하세요.",fg=MUTED)

    def reset(self):
        self.keyword.set("")
        self.site.current(0)
        self.role.current(0)
        self.refresh()

    def move(self,n):
        try:
            if n:
                self.nav.select_month(*parse_month(self.year.get(),self.month.get()))
                self.nav.move(n)
            else:self.nav.today(today_kst())
        except WorkScheduleError as exc:
            self.message.configure(text=str(exc),fg=DANGER)
            return False
        self.year.set(str(self.nav.year))
        self.month.set(f"{self.nav.month:02}")
        return self.refresh()

    def refresh(self,keep=False):
        saved=self.table.selected_ids()
        self.invalidate()
        try:
            self.host.authorize()
            self.nav.select_month(*parse_month(self.year.get(),self.month.get()))
            query=self.nav.criteria(self.site.get(),self.role.get(),self.keyword.get())
            view=self.host.comparison_loader(query)
            self.host.authorize()
            if view.criteria!=query:raise ValueError()
            self._query=query
            self.items=view.statistics
        except AuthError:
            self.invalidate()
            return False
        except WorkScheduleError as exc:
            self.message.configure(text=str(exc),fg=DANGER)
            return False
        except Exception:
            self.message.configure(text="월별 대타 조회 실패 · v10 DB와 연결 상태를 확인하세요.",fg=DANGER)
            return False
        if not keep:self.page=0
        self.render()
        if keep and saved and self.table.tree.exists(saved[0]):
            self.table.tree.selection_set(saved[0])
            self.table.tree.see(saved[0])
        return True

    def sort(self,key):
        self.desc=not self.desc if self.key==key else False
        self.key,self.page=key,0
        self.render()

    def render(self,delta=0):
        try:self.host.authorize()
        except AuthError:
            self.invalidate()
            return
        rows,self.page,pages=roster_page(self.items,self.key,self.desc,self.page+delta)
        for k,title in zip(FIELDS,HEADERS):
            suffix=(" ▼" if self.desc else " ▲") if k==self.key else ""
            self.table.tree.heading(k,text=title+suffix,command=lambda key=k:self.sort(key))
        self.table.set_rows((s.employee.employee_id,tuple(roster_values(s))) for s in rows)
        for s in rows:
            if s.count:
                self.table.tree.item(s.employee.employee_id,tags=("pending" if s.pending_count else "covered",))
        self.counter.configure(text=f"{self.page+1} / {pages}")
        self.prev.state(["disabled" if self.page==0 else "!disabled"])
        self.next.state(["disabled" if self.page+1>=pages else "!disabled"])
        self.message.configure(text=f"{len(self.items)}명 · 확정 전 · 대타 시작일 기준 · 실제 순근무는 근무 전·미확정이 있으면 미확정으로 표시합니다.",fg=MUTED)

    def open_child(self,mode):
        if self.child is not None:return
        try:self.host.authorize()
        except AuthError:
            self.invalidate()
            return
        selected=self.table.selected_ids()
        item=next((s for s in self.items if s.employee.employee_id in selected),None)
        if not item:
            self.message.configure(text="직원을 선택하세요.",fg=DANGER)
            return
        e=item.employee
        host=self.host
        wrap=tk.Frame(host,bg=BG)
        if mode=="calendar":
            from app.gui.pages.employee_schedule_calendar import EmployeeScheduleCalendar
            page=EmployeeScheduleCalendar(wrap,host.theme,host.spec,host.navigate,
                employee_id=e.employee_id,initial_date=self.nav.selected_date,on_back=self.back,
                query_loader=host.calendar_loader,authorize=host.authorize,
                comparison_loader=host.comparison_loader,attendance_factory=host.attendance_factory,
                edit_operation=host.edit_operation,substitution_operation=host.substitution_operation)
        else:
            from app.gui.pages.substitutions import SubstitutionListView
            first,last=month_bounds(self.nav.year,self.nav.month)
            button(wrap,f"‹ 월별 대타  ·  {e.name} ({e.employee_code})  ·  대타근무자 이력",self.back,
                   variant="secondary").pack(anchor="w",pady=4)
            page=SubstitutionListView(wrap,host.theme,host.substitution_operation)
            page.replacement_id=e.employee_id
            page.guide.configure(text="선택 직원이 대타로 배정된 이력입니다. 변경은 근무 일정 → 대타근무 관리에서 진행하세요.")
            for b in page.buttons.values():b.pack_forget()
            page.start.set(first.isoformat())
            page.end.set(last.isoformat())
        self.child,self.wrapper=page,wrap
        self.grid_remove()
        wrap.grid(row=0,column=0,sticky="nsew")
        page.pack(fill="both",expand=True)
        page.on_show()

    def close_child(self):
        if self.child is not None:
            self.child.on_hide()
            self.wrapper.destroy()
            self.child=self.wrapper=None

    def back(self):
        self.close_child()
        self.grid()
        return self.refresh(keep=True)
