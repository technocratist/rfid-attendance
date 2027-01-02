"""STEP 23.7 · unresolved shifts, sessions and review events."""
from datetime import timedelta
import tkinter as tk

from app.gui.attendance_table import WORKPLACE_FILTERS
from app.gui.comparison_policy import FLAGS
from app.gui.components import button,combobox,entry,label,panel
from app.gui.components.attendance_correction import AttendanceCorrectionDialog,stamp,duration
from app.gui.components.date_picker import DatePicker
from app.gui.components.table import DataTable,TableColumn
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import WHITE,MUTED,BLUE,DANGER
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.employee import WORKPLACES
from app.models.attendance_query import AttendanceQueryError
from app.models.work_schedule import WorkScheduleError
from app.services.attendance_review_service import FILTERS,CorrectionError

COLUMNS=(("근무일",106),("구분",95),("직원",94),("사번",80),("소속 지점",165),("검토 항목",230),
         ("예정 구간",148),("출근",90),("퇴근 / 태그",122),("휴게",88))
LABELS={f.value:v for f,v in FLAGS.items()}
LABELS.update(NO_OPEN_SESSION="출근 없는 퇴근 태그",SHIFT_DIRECTION_UNCLEAR="출퇴근 구분 불명확",
              CLOCK_REVERSED="시각 역전",ATTENDANCE_PERIOD_LOCKED="확정 기간",
              ALREADY_CHECKED_IN="이미 출근",REVIEW="태그 검토")


def values(row):
    def clock(t):
        text=stamp(t)
        return (text[11:] if text.startswith(row.day+" ") else text[5:] if len(text)==19 else text) or "—"
    plans=" / ".join(clock(a)+"~"+clock(b) for a,b in row.plans)
    source={"r":"근무 기록","s":"예정만","e":"퇴근 태그","t":"검토 태그"}[row.key[0]]
    return (row.day,source,row.person.name,row.person.code,WORKPLACES.get(row.person.workplace,"미지정"),
            " · ".join(row.tags),plans or "—",clock(row.start),clock(row.end),
            duration(row.rest) if row.rest is not None else "—")


class AttendanceReviewPage(PlaceholderPage):
    def __init__(self,parent,theme,spec,navigate,*,service=None,run=None,today=today_kst):
        self.service,self.run,self.today=service,run,today
        self.dialog=None
        if service is None:
            super().__init__(parent,theme,spec,navigate)
            return
        BasePage.__init__(self,parent,theme,spec,navigate)
        self.people=()
        self.rows={}
        self.page_index=0
        self.criteria=None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(2,weight=1)
        box=panel(self)
        box.grid(row=1,column=0,sticky="ew")
        box.columnconfigure(1,weight=1)
        box.columnconfigure(3,weight=1)
        self.start,self.end,self.keyword,self.workplace,self.kind=[tk.StringVar(self) for _ in range(5)]
        self.defaults()
        self.dates=[]
        for i,(title,v) in enumerate((("시작일",self.start),("종료일",self.end),
                                      ("이름·사번",self.keyword),("소속 지점",self.workplace))):
            r,j=divmod(i,2)
            label(box,theme,title,bg=WHITE).grid(row=r,column=j*2,padx=9)
            if r==0:
                w=DatePicker(box,theme,v,title=title,today=today,max_date=today)
                self.dates.append(w)
            elif j==0:
                w=entry(box,theme,textvariable=v,width=12)
                w.bind("<Return>",lambda e:self.refresh())
            else:
                w=combobox(box,theme,values=WORKPLACE_FILTERS,textvariable=v,width=16)
            w.grid(row=r,column=j*2+1,sticky="ew",padx=5,pady=5)
        combobox(box,theme,values=FILTERS,textvariable=self.kind,width=14).grid(
            row=0,column=4,columnspan=2,sticky="ew",padx=8)
        button(box,"조회",self.refresh,width=7).grid(row=1,column=4)
        button(box,"초기화",self.reset,variant="secondary",width=8).grid(row=1,column=5,padx=6)
        tools=tk.Frame(self,bg=self.cget("bg"))
        tools.grid(row=2,sticky="ew",pady=9)
        self.info=label(tools,theme,fg=BLUE)
        self.info.pack(side="left")
        button(tools,"자동 판정 설정",lambda:self.decision("tolerance"),variant="secondary",width=13).pack(side="right")
        button(tools,"일괄 확정",lambda:self.decision("bulk"),width=10).pack(side="right",padx=5)
        button(tools,"선택 기록 열기",self.open_selected).pack(side="right")
        button(tools,"+ 근무 수동 등록",self.create,variant="secondary").pack(side="right",padx=6)
        actions=tk.Frame(self,bg=self.cget("bg"))
        actions.grid(row=0,sticky="ew",pady=(0,6))
        self.alerts=None
        button(actions,"근태 검토",lambda:self.switch(False),width=9).pack(side="left",padx=(0,6))
        for title,key in (("실적 배분","allocate"),("휴가·승인 결근","leave"),("일별 근태 판정","judge"),("근태 확정","confirm")):
            button(actions,title,lambda k=key:self.switch(False,k),variant="secondary",width=11).pack(side="left",padx=(0,6))
        button(actions,"근태 알림",lambda:self.switch(True),width=10).pack(side="left")
        button(actions,"알림 설정",lambda:self.switch(True,"settings"),variant="secondary",width=10).pack(side="left",padx=5)
        self.rowconfigure(2,weight=0)
        self.rowconfigure(3,weight=1)
        self.table=DataTable(self,[TableColumn("c"+str(i),t,w) for i,(t,w) in enumerate(COLUMNS)])
        self.table.grid(row=3,sticky="nsew")
        tree=self.table.tree
        tree.tag_configure("warn",foreground=DANGER,background="#FFF4F1")
        tree.tag_configure("locked",foreground=MUTED,background="#EEF1F6")
        tree.bind("<<TreeviewSelect>>",self.describe)
        tree.bind("<Double-1>",lambda e:self.open_selected() if tree.identify_row(e.y) else None)
        tree.bind("<Return>",lambda e:self.open_selected())
        footer=tk.Frame(self,bg=self.cget("bg"))
        footer.grid(row=4,sticky="ew",pady=6)
        footer.columnconfigure(0,weight=1)
        self.note=label(footer,theme,fg=MUTED,wraplength=580)
        self.note.grid(row=0,column=0,sticky="ew")
        self.prev=button(footer,"‹ 이전",lambda:self.turn(-1),variant="secondary",width=6)
        self.prev.grid(row=0,column=1)
        self.number=label(footer,theme,fg=MUTED)
        self.number.grid(row=0,column=2,padx=5)
        self.next_button=button(footer,"다음 ›",lambda:self.turn(1),variant="secondary",width=6)
        self.next_button.grid(row=0,column=3)

        self.review_widgets=(box,tools,self.table,footer)

    def switch(self,alerts,mode=None):
        if self.dialog:
            self.dialog.lift()
            return
        if alerts:
            from app.gui.pages.attendance_alerts import AttendanceAlertPage
            if self.alerts is None:
                self.alerts=AttendanceAlertPage(self)
            for w in self.review_widgets:
                w.grid_remove()
            self.alerts.grid(row=1,column=0,rowspan=4,sticky="nsew")
            self.alerts.visible=True
            self.alerts.refresh()
            if mode=="settings" and self.alerts.visible:
                self.alerts.settings()
        else:
            if self.alerts and self.alerts.visible:
                self.alerts.hide()
                for w in self.review_widgets:
                    w.grid()
                if mode:
                    self.refresh()
            if mode:
                self.decision(mode)
            else:
                self.refresh()

    def defaults(self):
        today=self.today()
        self.start.set((today-timedelta(days=30)).isoformat())
        self.end.set(today.isoformat())
        self.keyword.set("")
        self.workplace.set("전체")
        self.kind.set(FILTERS[0])

    def reset(self):
        self.defaults()
        self.refresh()

    def refresh(self,message=""):
        if self.alerts and self.alerts.visible:
            return self.alerts.refresh()
        try:
            self.people,items=self.run(lambda:self.service.search(self.start.get(),self.end.get()))
            self.rows={x.key:x for x in items if x.matches(self.keyword.get(),
                         WORKPLACE_FILTERS[self.workplace.get()],self.kind.get())}
            criteria=tuple(v.get() for v in (self.start,self.end,self.keyword,self.workplace,self.kind))
            if criteria!=self.criteria:
                self.page_index=0
            self.criteria=criteria
            self.render()
            self.info.configure(text=f"{message}  {self.kind.get()}  {len(self.rows):,}건".strip(),fg=BLUE)
            self.describe()
        except AuthError:
            self.on_hide()
        except (CorrectionError,AttendanceQueryError,WorkScheduleError) as exc:
            self.on_hide()
            self.info.configure(text="조회 불가",fg=DANGER)
            self.note.configure(text=str(exc))

    def turn(self,step):
        try:
            self.run(lambda:None)
        except AuthError:
            self.on_hide()
            return
        self.page_index+=step
        self.render()
        self.table.tree.yview_moveto(0)
        self.describe()

    def render(self):
        size=200
        count=max(1,(len(self.rows)+size-1)//size)
        self.page_index=max(0,min(count-1,self.page_index))
        self.number.configure(text=f"{self.page_index+1} / {count}")
        self.prev.configure(state="normal" if self.page_index else "disabled")
        self.next_button.configure(state="normal" if self.page_index+1<count else "disabled")
        begin=self.page_index*size
        keys=list(self.rows)[begin:begin+size]
        self.table.set_rows([(k,values(self.rows[k])) for k in keys])
        for key in keys:
            x=self.rows[key]
            if "무효" in x.tags or "확정·보호" in x.tags:
                self.table.tree.item(key,tags=("locked",))
            elif "퇴근 누락" in x.tags or "출근 누락" in x.tags:
                self.table.tree.item(key,tags=("warn",))

    def selected(self):
        return self.rows.get(next(iter(self.table.selected_ids()),None))

    def describe(self,*_):
        item=self.selected()
        text="예정·실제 차이는 검토용입니다. 퇴근 태그가 있으면 태그 행에서 출근을 보완하세요."
        if item:
            text=" · ".join(LABELS.get(v,v) for v in item.detail.split(" · ") if v)
            text=item.person.title+"   |   "+" · ".join(item.tags)+"   "+text
            if item.key.startswith("t:"):
                text+="   |   출퇴근 기록 → 예외 이벤트에서 확인하세요."
        self.note.configure(text=text)

    def open_selected(self):
        item=self.selected()
        if not item:
            self.note.configure(text="기록을 선택하세요.")
        elif "확정·보호" in item.tags or "무효" in item.tags:
            self.note.configure(text="확정·보호 또는 무효 처리된 기록은 변경할 수 없습니다.")
        elif item.key.startswith("t:"):
            self.describe()
        else:
            self.open_dialog(item)

    def create(self):
        self.open_dialog(None)

    def open_dialog(self,item):
        if self.dialog:
            self.dialog.lift()
            return
        if not self.people:
            self.note.configure(text="등록 가능한 직원이 없습니다. 조회 조건을 확인하세요.")
            return
        try:
            original=self.run(lambda:self.service.original(item) if item and item.key.startswith("r:")
                              else (None,None,item.end if item else None))
            self.dialog=AttendanceCorrectionDialog(self,item,original)
        except AuthError:
            self.on_hide()
        except CorrectionError as exc:
            self.note.configure(text=str(exc))

    def decision(self,mode):
        from app.gui.components.attendance_decision import (
            JudgmentDialog,LeaveDialog,WorkAllocationDialog,WorkAllocationService)
        if self.dialog:
            self.dialog.lift()
            return
        if mode!="tolerance" and not self.people:
            self.note.configure(text="직원 목록을 먼저 조회하세요.")
            return
        item=self.selected()
        try:
            if mode=="tolerance":
                from app.gui.components.attendance_tolerance import AttendanceToleranceSettingsDialog
                from app.services.attendance_tolerance import AttendanceToleranceService
                api=AttendanceToleranceService(self.service.edits.access)
                self.dialog=AttendanceToleranceSettingsDialog(self,api,self.run(api.settings))
                return
            if mode=="bulk":
                from app.gui.components.attendance_bulk import AttendanceBulkConfirmationPage
                self.run(lambda:None)
                self.dialog=AttendanceBulkConfirmationPage(self)
                return
            if mode=="allocate":
                if not item or not item.key.startswith("r:") or "확정·보호" in item.tags:
                    raise CorrectionError("전체 또는 미확정에서 수정 가능한 근무 기록을 선택하세요.")
                snap=self.run(lambda:WorkAllocationService(self.service.edits.access).load(item.key[2:]))
                self.dialog=WorkAllocationDialog(self,item,snap)
            else:
                self.run(lambda:None)
                from app.gui.components.attendance_confirmation import AttendanceConfirmPanel
                self.dialog=(AttendanceConfirmPanel if mode=="confirm" else LeaveDialog if mode=="leave" else JudgmentDialog)(self,item)
                if not self.dialog.winfo_exists():
                    self.dialog=None
        except AuthError:
            self.on_hide()
        except (CorrectionError,WorkScheduleError) as exc:
            self.note.configure(text=str(exc))

    def on_show(self):
        if self.service:
            self.refresh()

    def on_hide(self):
        if self.service:
            if self.dialog:
                self.dialog.close()
            if self.alerts:
                self.alerts.hide()
                for w in self.review_widgets:
                    w.grid()
            for picker in self.dates:
                picker.close()
            self.people,self.rows=(),{}
            self.table.set_rows([])
            self.number.configure(text="")
            self.prev.configure(state="disabled")
            self.next_button.configure(state="disabled")
            self.note.configure(text="")
            self.info.configure(text="")

    on_close=on_hide
