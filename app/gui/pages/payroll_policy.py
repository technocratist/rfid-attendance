"""Minimum wage maintenance, current rules and read-only historical revisions."""
import tkinter as tk
from datetime import date,timedelta
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.pages.base import BasePage
from app.gui.components import button,entry,label,panel
from app.gui.components.table import DataTable,TableColumn
from app.gui.components.attendance_decision import Editor
from app.gui.styles import WHITE,BLUE,MUTED,DANGER
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.services.minimum_wage_service import WageInput,CorrectionError,require,OPEN_END


def last_day(end):
    return "" if end==OPEN_END else (date.fromisoformat(end)-timedelta(days=1)).isoformat()


def display(w,today,history):
    status="이력" if history else ("예정" if today<w.effective_from else
                                  "종료" if today>=w.effective_to else "적용 중")
    return (status,w.effective_from,last_day(w.effective_to) or "무기한",
            f"{w.hourly_wage_krw:,}원",w.source_title or "확인 필요",w.verified_on or "미확인",
            f"v{w.revision}",w.source_url,w.note)


class MinimumWageDialog(Editor):
    def __init__(self,page,old):
        super().__init__(page,None,"최저시급 변경" if old else "최저시급 등록")
        self.old=old
        self.text("전체 지점 공통   ·   적용 마지막 날은 해당 날짜를 포함합니다.",BLUE)
        if old:
            self.text("원래 시작일을 유지하면 정정합니다. 이후 날짜로 바꾸면 그날부터 새 정책이 적용됩니다.")
        dates=self.line()
        self.first=self.calendar(dates,"적용 시작일",True)
        self.last=self.calendar(dates,"마지막 날",True)
        if old:
            self.first.set(old.effective_from)
            self.last.set(last_day(old.effective_to))
        else:
            self.last.set(f"{page.today().year}-12-31")
        self.open_end=tk.BooleanVar(self,not self.last.get())
        tk.Checkbutton(dates,text="무기한",variable=self.open_end,bg=WHITE).pack(side="left")
        def field(title,value):
            bar=self.line()
            label(bar,self.theme,title,bg=WHITE,width=15).pack(side="left")
            v=tk.StringVar(self,value)
            entry(bar,self.theme,textvariable=v).pack(side="left",fill="x",expand=True)
            return v
        self.amount=field("최저시급 (원) *",str(old.hourly_wage_krw) if old else "")
        self.title_var=field("공식 고시 출처 *",(old.source_title or "") if old else "")
        self.url=field("참조 URL *",old.source_url if old else "")
        self.verified=self.calendar(self.line(),"공식 자료 확인일 *")
        self.verified.set((old.verified_on or "") if old else "")
        self.note=field("비고",old.note if old else "")
        self.text("공식 자료를 직접 확인한 뒤 확인일을 선택하세요. 계약 시급은 자동으로 변경되지 않습니다.")

    def save(self):
        raw=self.amount.get().strip()
        require(raw.isascii() and raw.isdigit() and len(raw)<=19,"시급은 쉼표 없이 숫자로 입력하세요.")
        data=WageInput(self.first.get(),"" if self.open_end.get() else self.last.get(),int(raw),
                       self.title_var.get(),self.url.get(),self.verified.get(),self.note.get())
        self.page.service.validate(data)
        if self.old:
            require(self.old.effective_from<=data.first<self.old.effective_to,
                    "선택한 정책의 적용 기간 안에서 시작일을 지정하세요.")
        before=f"기존 {self.old.hourly_wage_krw:,}원 → " if self.old else ""
        self.commit(f"전체 지점 최저시급   {before}{data.amount:,}원\n{data.first} ~ {data.last or '무기한'}",
                    lambda:self.page.service.save(data,self.reason.get(),self.old))


class MinimumWagePage(PlaceholderPage):
    def __init__(self,parent,theme,spec,navigate,*,service=None,run=None):
        self.service,self.run,self.today=service,run,today_kst
        self.dialog=None
        if service is None:
            super().__init__(parent,theme,spec,navigate)
            return
        BasePage.__init__(self,parent,theme,spec,navigate)
        self.columnconfigure(0,weight=1)
        self.rowconfigure(2,weight=1)
        self.heading=label(self,theme,"최저시급",font="section",fg=BLUE)
        self.heading.grid(row=0,sticky="ew",pady=8)
        bar=panel(self)
        bar.grid(row=1,sticky="ew",pady=8)
        self.history=tk.BooleanVar(self,False)
        tk.Checkbutton(bar,text="이전 버전 포함",bg=WHITE,variable=self.history,command=self.refresh).pack(side="left")
        self.buttons=[]
        for text,fn in (("최저시급 등록",self.edit),("선택 정책 변경",lambda:self.edit(True))):
            w=button(bar,text,fn,state="disabled")
            w.pack(side="right",padx=4,pady=5)
            self.buttons.append(w)
        button(bar,"새로고침",self.refresh,variant="secondary").pack(side="right")
        columns=[("구분",90),("시작일",110),("마지막 날",110),("시급",100),("공식 출처",190),
                 ("확인일",110),("버전",80),("참조 URL",320),("비고",200)]
        self.table=DataTable(self,[TableColumn(str(i),name,width) for i,(name,width) in enumerate(columns)])
        self.table.configure(width=500,height=160)
        self.table.grid_propagate(False)
        self.table.grid(row=2,sticky="nsew")
        self.message=label(self,theme,fg=MUTED)
        self.message.grid(row=3,sticky="ew",pady=8)
        self.rows={}

    def refresh(self,message=""):
        for w in self.buttons:
            w.configure(state="disabled")
        self.table.set_rows([])
        self.rows={}
        past=self.history.get()
        try:
            rows,current,editable=self.run(lambda:self.service.list(history=past))
        except AuthError:
            return
        except CorrectionError as exc:
            self.heading.configure(text="최저시급")
            self.message.configure(text=str(exc),fg=DANGER)
            return
        today=self.today().isoformat()
        title=f"{current.hourly_wage_krw:,}원" if current else "미등록"
        if current and not current.verified_on:
            title+="  ·  공식 자료 확인 필요"
        self.heading.configure(text=f"최저시급   {title}     {today} 기준  ·  전체 지점 공통")
        self.rows={f"{x.wage_rule_id}:{x.revision}":x for x in rows}
        self.table.set_rows((key,display(w,today,past)) for key,w in self.rows.items())
        if editable and not past:
            for w in self.buttons:
                w.configure(state="normal")
        self.message.configure(text=f"{message}   {len(rows)}건   ·   "+(
            "이전 버전 포함 시 조회만 가능합니다." if past else
            "정책 변경 시 지급 기준만 변경되며 계약 시급은 유지됩니다." if editable else
            "정책 변경은 최고 관리자만 가능합니다."),fg=MUTED)

    def edit(self,change=False):
        if self.dialog:
            self.dialog.lift()
            return
        try:
            self.run(lambda:None)
        except AuthError:
            return
        selection=self.table.selected_ids()
        if change and not selection:
            self.message.configure(text="변경할 정책을 선택하세요.",fg=DANGER)
            return
        self.dialog=MinimumWageDialog(self,self.rows[selection[0]] if change else None)

    def on_show(self):
        if self.service:
            self.refresh()

    def on_hide(self):
        if self.dialog:
            self.dialog.close()

    on_close=on_hide


PayrollPolicyPage=MinimumWagePage
