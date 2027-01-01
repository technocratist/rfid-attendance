"""Live local alerts. Polling reads never count as user activity."""
import tkinter as tk
from tkinter import ttk
import time
from app.gui.components import button,label,entry,combobox
from app.gui.components.attendance_decision import Editor
from app.gui.components.attendance_correction import stamp
from app.gui.components.date_picker import DatePicker
from app.gui.components.table import DataTable,TableColumn
from app.gui.attendance_table import WORKPLACE_FILTERS
from app.gui.styles import WHITE,DANGER,BLUE
from app.models.auth import AuthError
from app.models.employee import WORKPLACES
from app.services.attendance_alert import (AttendanceAlertService,AttendanceAlertSettings,
    KINDS,SWITCHES,MINUTES,require)
from app.repositories.attendance_alert_repository import STATES
from app.services.attendance_correction_service import CorrectionError


def health(at,interval):
    if not at:
        return "검사 이력 없음 · 직원용 CLI·GUI 실행 확인"
    age=time.time()-at
    return ("검사 지연 · " if age>interval*2+5 or age<0 else "")+"최근 검사 "+stamp(at)


def headline(result):
    counts,latest,at,suspects,interval=result
    totals="   ·   ".join(f"{title} {counts[k]}건" for k,title in KINDS.items())
    recent="   /   ".join(r["name"]+" "+KINDS[r["event_type"]]+" "+stamp(r["detected_at"])[5:16] for r in latest)
    return f"{totals}   ·   지각 의심 {suspects}명   |   {health(at,interval)}\n최근 미해소   "+(recent or "없음")


class AttendanceAlertSettingsDialog(Editor):
    def __init__(self,page,old,can_edit):
        super().__init__(page,None,"근태 알림 설정")
        self.old=old
        self.can_edit=can_edit
        self.text("로그인 지점에 적용 · 다음 검사부터 반영됩니다. 지각 의심은 근태 판정을 변경하지 않습니다.")
        self.values={}
        for field,title in MINUTES.items():
            bar=self.line()
            label(bar,self.theme,title,bg=WHITE).pack(side="left")
            v=tk.StringVar(self,str(getattr(old,field)))
            self.values[field]=v
            entry(bar,self.theme,textvariable=v,width=10).pack(side="right")
        bar=self.line()
        for i,(field,title) in enumerate(SWITCHES.items()):
            v=tk.BooleanVar(self,getattr(old,field))
            self.values[field]=v
            ttk.Checkbutton(bar,text=title,variable=v).grid(row=i//3,column=i%3,padx=14,pady=6,sticky="w")
        self.text("유형을 끄면 기존 해당 알림은 다음 검사에서 대상 제외됩니다. 해소 알림 설정은 전송 후보에만 적용됩니다.")
        if not can_edit:
            self.text("정책 변경은 최고 관리자만 가능합니다.",DANGER)
            for w in self.bar.winfo_children():
                if "text" in w.keys() and w.cget("text")=="저장":
                    w.configure(state="disabled")

    def save(self):
        require(self.can_edit,"최고 관리자 권한이 필요합니다.")
        try:
            new=AttendanceAlertSettings(**{k:int(v.get()) if k in MINUTES else v.get()
                                           for k,v in self.values.items()})
        except ValueError:
            raise CorrectionError("감지 기준과 검사 주기는 정수로 입력하세요.") from None
        self.commit("알림 정책을 변경합니다.",lambda:self.page.alerts.service.configure(
                    self.old,new,self.reason.get()))


class Acknowledge(Editor):
    def __init__(self,page,row):
        super().__init__(page,None,"근태 알림 확인")
        self.geometry("620x260")
        self.row=row
        self.text(row["name"]+" · "+stamp(row["segment_start"])+" · "+KINDS[row["event_type"]],BLUE)
        self.text("이 알림만 해소합니다. 출퇴근 기록과 근태 판정은 그대로 유지됩니다.")
    def save(self):
        self.commit("검토한 알림을 해소합니다.",lambda:self.page.alerts.service.acknowledge(
            self.row["alert_id"],self.row["revision"],self.reason.get()))


class AttendanceAlertPage(tk.Frame):
    def __init__(self,page):
        super().__init__(page,bg=WHITE)
        self.page=page
        self.service=AttendanceAlertService(page.service.edits.access)
        self.timer=None
        self.visible=False
        self.rows={}
        self.dates=[]
        self.variables=[tk.StringVar(self) for _ in range(6)]
        self.maps=[WORKPLACE_FILTERS,{"전체":"",**{v:k for k,v in KINDS.items()}},
                   {"전체":"",**{v:k for k,v in STATES.items()}}]
        for i,title in enumerate(("시작일","종료일","이름·사번","소속 지점","알림 유형","처리 상태")):
            x,y=i%3*2,i//3
            label(self,page.theme,title,bg=WHITE).grid(row=y,column=x,padx=6)
            var=self.variables[i]
            if i<2:
                field=DatePicker(self,page.theme,var,title=title,max_date=page.today)
                self.dates.append(field)
            elif i==2:
                field=entry(self,page.theme,textvariable=var,width=14)
                field.bind("<Return>",lambda _:self.refresh())
            else:
                var.set("미해소" if i==5 else "전체")
                field=combobox(self,page.theme,textvariable=var,values=self.maps[i-3],width=14)
            self.columnconfigure(x+1,weight=1)
            field.grid(row=y,column=x+1,sticky="ew",padx=6,pady=6)
        bar=tk.Frame(self,bg=WHITE)
        bar.grid(row=2,columnspan=6,sticky="ew",pady=6)
        for title,command in (("조회",self.refresh),("초기화",self.reset),("관련 근태",self.open_record),
                              ("확인·해소",self.ack)):
            button(bar,title,command,width=11,variant="secondary").pack(side="left",padx=3)
        self.note=label(self,page.theme,"",fg=BLUE,bg=WHITE)
        self.note.grid(row=3,columnspan=6,sticky="ew",padx=8,pady=5)
        self.rowconfigure(4,weight=1)
        fields=[("알림 유형",112),("상태",92),("직원",90),("사번",82),("소속 지점",162),
                ("기준 구간 시작",162),("감지 시각",162),("해소 시각",162)]
        self.table=DataTable(self,[TableColumn("c"+str(i),t,w) for i,(t,w) in enumerate(fields)])
        self.table.grid(row=4,columnspan=6,sticky="nsew")
        self.table.tree.tag_configure("live",foreground=DANGER,background="#FFF3F1")
        self.table.tree.bind("<Double-1>",lambda e:self.open_record() if self.table.tree.identify_row(e.y) else None)

    def reset(self):
        for v,x in zip(self.variables,("","","","전체","전체","미해소")):
            v.set(x)
        self.refresh()

    def refresh(self):
        if not self.visible:
            return
        if self.timer:
            self.after_cancel(self.timer)
            self.timer=None
        a,b,q,*filters=[v.get() for v in self.variables]
        try:
            args=[d[k] for d,k in zip(self.maps,filters)]
            rows,at=self.page.run(lambda:self.service.search(a,b,q,*args))
            self.rows={r["alert_id"]:r for r in rows}
            pos=self.table.tree.yview()
            self.table.set_rows([(key,(KINDS[r["event_type"]],STATES[r["status"]],r["name"],
                r["employee_code"],WORKPLACES.get(r["workplace_code"],"미지정"),
                stamp(r["segment_start"]),stamp(r["detected_at"]),stamp(r["resolved_at"])))
                for key,r in self.rows.items()])
            if pos:
                self.table.tree.yview_moveto(pos[0])
            for key,r in self.rows.items():
                if r["status"]=="ACTIVE":
                    self.table.tree.item(key,tags=("live",))
            self.note.configure(text=f"기준 구간 시작일 기준 · {len(rows)}건 · 최근 검사 {stamp(at) or '없음'}")
        except AuthError:
            return
        except (ValueError,CorrectionError,KeyError) as exc:
            self.rows={}
            self.table.set_rows([])
            self.note.configure(text=str(exc) if isinstance(exc,CorrectionError) else "날짜 및 조건을 확인하세요.")
        if self.visible:
            self.timer=self.after(10000,self.refresh)

    def chosen(self):
        row=self.rows.get(next(iter(self.table.selected_ids()),None))
        if not row:
            self.note.configure(text="알림을 선택하세요.")
        return row

    def ack(self):
        r=self.chosen()
        if r and r["status"]=="ACTIVE":
            self.page.dialog=Acknowledge(self.page,r)
        elif r:
            self.note.configure(text="미해소 알림만 확인할 수 있습니다.")

    def settings(self):
        try:
            values=self.page.run(self.service.settings)
            self.page.dialog=AttendanceAlertSettingsDialog(self.page,*values)
        except AuthError:
            return
        except CorrectionError as exc:
            self.note.configure(text=str(exc))

    def open_record(self):
        r=self.chosen()
        if r:
            p=self.page
            p.start.set(r["work_date"])
            p.end.set(r["work_date"])
            p.keyword.set(r["employee_code"])
            p.workplace.set("전체")
            p.kind.set("전체")
            p.switch(False)

    def hide(self):
        self.visible=False
        if self.timer:
            self.after_cancel(self.timer)
            self.timer=None
        for d in self.dates:
            d.close()
        self.rows={}
        self.table.set_rows([])
        self.grid_remove()
