"""Selected-day summary and exact STEP 21 drill-down."""
import tkinter as tk
from app.gui.components import label, button, combobox
from app.gui.components.table import DataTable, TableColumn
from app.gui.comparison_policy import day_rows, measures, flag_text, actual_range
from app.gui.styles import WHITE, MUTED, SUCCESS, DANGER, NOTE_INK, BLUE
from app.models.auth import AuthError
from app.models.schedule_comparison import ScheduleReviewFlag as F


class ScheduleComparisonPanel(tk.Frame):
    def __init__(self,parent,theme,authorize,loader,opener):
        super().__init__(parent,bg=WHITE)
        self.authorize,self.loader,self.opener=authorize,loader,opener
        self.columnconfigure(0,weight=1)
        self.view=None
        self.rows={}
        self.day=None
        self.preferred=None
        title=tk.Frame(self,bg=WHITE)
        title.grid(row=0,column=0,sticky="ew")
        label(title,theme,"예정 · 실제 비교",font="section",bg=WHITE).pack(side="left")
        label(title,theme,"확정 전",fg=BLUE,bg="#EAF2FF",padx=7,pady=3).pack(side="left",padx=8)
        self.status=label(title,theme,font="small",fg=MUTED,bg=WHITE)
        self.status.pack(side="right")
        cols=(("who","직원 · 사번",150),("status","검토 항목",200),("plan","예정 구간",184),
              ("actual","RFID 구간",160),("start","출근 차이",96),("end","퇴근 차이",96),("net","순근무 차이",108))
        self.table=DataTable(self,[TableColumn(k,t,w,65,stretch=False) for k,t,w in cols],height=4)
        self.table.grid(row=1,column=0,sticky="ew",pady=5)
        self.table.configure(width=360,height=175)
        self.table.grid_propagate(False)
        for tag,fg,bg in (("review",NOTE_INK,"#FFF5E0"),("ok",SUCCESS,"#ECF9F1"),
                          ("skip",MUTED,"#F1F4F8"),("wait",BLUE,"#EBF3FF")):
            self.table.tree.tag_configure(tag,foreground=fg,background=bg)
        self.badge=label(self,theme,bg=WHITE,wraplength=430,pady=3)
        self.badge.grid(row=2,column=0,sticky="ew")
        self.details=DataTable(self,[TableColumn(k,t,95,60) for k,t in
                                    (("item","항목"),("plan","예정"),("actual","실제"),("diff","실제 − 예정"))],height=5)
        self.details.grid(row=3,column=0,sticky="ew")
        self.details.configure(width=360,height=215)
        self.details.grid_propagate(False)
        bar=tk.Frame(self,bg=WHITE)
        bar.grid(row=4,column=0,sticky="ew",pady=5)
        self.picker=combobox(bar,theme,width=22)
        self.picker.pack(side="left",fill="x",expand=True)
        self.go=button(bar,"출퇴근 기록 보기",self.open_record,variant="secondary")
        self.go.pack(side="right",padx=(6,0))
        label(self,theme,"예정 시작일 기준 · 휴게 미등록은 미확정 · 복수 연결은 배분 전 합계 제외",
              font="small",fg=MUTED,bg=WHITE,wraplength=430).grid(row=5,column=0,sticky="ew")
        self.table.tree.bind("<<TreeviewSelect>>",self.select)
        self.table.tree.bind("<Double-1>",self.open_record)
        self.clear()

    def clear(self):
        self.view=None
        self.rows={}
        self.table.set_rows(())
        self.status.configure(text="")
        self.reset_selection()

    def reset_selection(self):
        self.details.set_rows(())
        self.picker.set("")
        self.picker.configure(values=())
        self.badge.configure(text="",bg=WHITE)
        self.go.state(["disabled"])

    def load(self,query):
        self.clear()
        try:
            view=self.loader(query)
            self.authorize()
            if view.criteria!=query:
                raise ValueError()
            self.view=view
        except AuthError:
            self.clear()
        except Exception:
            self.status.configure(text="비교 불가 · v10 DB와 연결 확인",fg=DANGER)

    def show_day(self,day):
        if self.view is None:
            return
        self.day=day
        self.reset_selection()
        pairs=list(day_rows(self.view,day))
        self.rows={str(i):r for i,(r,_) in enumerate(pairs)}
        self.table.set_rows((str(i),values) for i,(_,values) in enumerate(pairs))
        for i,r in self.rows.items():
            tag="review" if r.needs_review else "skip" if F.EXCLUDED in r.flags else "ok" if F.MATCHED in r.flags else "wait"
            self.table.tree.item(i,tags=(tag,))
        self.status.configure(text=f"{len(pairs)}건 · 검토 {sum(r.needs_review for r in self.rows.values())}건",fg=MUTED)
        if pairs:
            fallback=next((k for k,r in self.rows.items()
                           if any(s.schedule_id==self.__dict__.get("preferred_plan")
                                  for s in r.schedules)),"0")
            target=next((k for k,r in self.rows.items()
                         if any(a.record_id==self.__dict__.get("preferred") for a in r.records)),fallback)
            self.table.tree.selection_set(target)
            self.table.tree.see(target)
            self.select()
        else:
            self.badge.configure(text="해당 날짜에 비교할 일정이나 기록이 없습니다.",fg=MUTED)

    def selected(self):
        return self.rows.get(next(iter(self.table.selected_ids()),None))

    def select(self,event=None):
        row=self.selected()
        if row is None:
            if self.rows:self.reset_selection()
            return
        try:self.authorize()
        except AuthError:
            self.clear()
            return
        self.reset_selection()
        note=flag_text(row)
        if F.ALLOCATION_REQUIRED in row.flags:
            note+=f"  |  일정 {len(row.schedules)}건 · 실제 {len(row.records)}건"
        self.badge.configure(text=note,fg=NOTE_INK if row.needs_review else BLUE,
                             bg="#FFF5E0" if row.needs_review else "#EBF3FF",padx=6)
        self.details.set_rows((v[0],v) for v in measures(row))
        if row.records and self.opener:
            self.picker.configure(values=[f"{i+1}  {r.work_date}  {actual_range(r,self.day)}"
                                          for i,r in enumerate(row.records)])
            self.picker.current(next((i for i,a in enumerate(row.records)
                                      if a.record_id==self.__dict__.get("preferred")),0))
            self.go.state(["!disabled"])

    def open_record(self,event=None):
        row=self.selected()
        idx=self.picker.current()
        if row is None or not self.opener or not 0<=idx<len(row.records):
            return False
        try:
            self.authorize()
            self.preferred=row.records[idx].record_id
            return self.opener(row.records[idx])
        except AuthError:
            self.clear()
            return False
