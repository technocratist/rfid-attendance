"""Branch policy editor. Simulation never issues a confirmable preview."""
import tkinter as tk
from tkinter import messagebox
from app.gui.attendance_table import WORKPLACE_FILTERS
from app.gui.components import button, entry, label
from app.gui.components.attendance_decision import Editor, BLUE, WHITE
from app.services.attendance_bulk import AttendanceToleranceSimulationService
from app.services.attendance_tolerance import AttendanceToleranceSettings, DIRECTIONS, require


class AttendanceTolerancePreviewDialog:
    @staticmethod
    def format(before,after):
        def line(name,s):
            rate = "대상 없음" if s.rate is None else f"{s.rate:.2f}%"
            return (f"{name}   {rate}\n정시 {s.exact}건   허용 {s.tolerated}건   "
                    f"검토 {s.review}건   정기 휴무 {s.rest}건")
        return (line("현재 설정",before)+"\n\n"+line("변경안",after)+
                "\n\n미확정 근무일 중 자동 처리 가능한 비율입니다.\n"
                "정기 휴무는 비율에서 제외합니다. 설정과 근태 기록은 변경되지 않습니다.")

    @classmethod
    def show(cls,parent,results):
        messagebox.showinfo("자동 판정 시뮬레이션",cls.format(*results),parent=parent)


class AttendanceToleranceSettingsDialog(Editor):
    def __init__(self,page,api,snapshot):
        super().__init__(page,None,"자동 판정 설정")
        self.api=api
        self.old,editable=snapshot
        edits=page.service.edits
        self.simulator=AttendanceToleranceSimulationService(edits.access,now=edits.now)
        self.text("로그인 지점 전체 적용   ·   현재 "+self.old.label(),BLUE)
        self.enabled=tk.BooleanVar(self)
        self.allocate=tk.BooleanVar(self)
        bar=self.line()
        for title,var in (("허용 오차 사용",self.enabled),("허용 정책 사용 시 실적 자동 배분",self.allocate)):
            tk.Checkbutton(bar,text=title,variable=var,bg=WHITE).pack(side="left",padx=5)
        button(bar,"기본값 복원",lambda:self.fill(AttendanceToleranceSettings()),
               variant="secondary").pack(side="right")
        self.fields={}
        for key,title in DIRECTIONS.items():
            bar=self.line()
            toggle=tk.BooleanVar(self)
            tk.Checkbutton(bar,text=title,variable=toggle,bg=WHITE,width=14,anchor="w").pack(side="left")
            values=[]
            for unit in ("분","초"):
                var=tk.StringVar(self)
                entry(bar,self.theme,textvariable=var,width=6).pack(side="left",padx=6)
                label(bar,self.theme,unit,bg=WHITE).pack(side="left")
                values.append(var)
            self.fields[key]=(toggle,*values)
        self.fill(self.old)
        self.text("각 방향 최대 60분, 경계값 포함. 꺼진 방향은 0초입니다. 지각·지연 퇴근은 알림 기준 미만으로 설정하세요.")
        self.text("시뮬레이션 기간과 소속 필터는 조회에만 적용됩니다. 저장해도 기존 근태는 자동 변경되지 않습니다.",BLUE)
        bar=self.line()
        self.first=self.calendar(bar,"시작일")
        self.last=self.calendar(bar,"종료일")
        self.first.set(page.start.get())
        self.last.set(page.end.get())
        bar=self.line()
        self.site=self.choice(bar,"소속 지점",{v:k for k,v in WORKPLACE_FILTERS.items()},24)
        self.site.choose(WORKPLACE_FILTERS[page.workplace.get()])
        button(bar,"처리율 비교",lambda:self.guard(self.simulate)).pack(side="right")
        self.text("실제 시간은 그대로 배분됩니다. 급여 인정 시간과 별개입니다." if editable
                  else "시뮬레이션만 가능합니다. 저장은 최고 관리자에게 요청하세요.")
        if not editable:
            self.save_button.configure(state="disabled")
            self.reason.configure(state="disabled")

    def fill(self,cfg):
        self.enabled.set(cfg.enabled)
        self.allocate.set(cfg.auto_allocate)
        for key,(toggle,m,s) in self.fields.items():
            toggle.set(getattr(cfg,key+"_on"))
            minutes,seconds=divmod(getattr(cfg,key),60)
            m.set(str(minutes))
            s.set(str(seconds))

    def read(self):
        values={}
        for key,(toggle,m,s) in self.fields.items():
            a,b=m.get().strip(),s.get().strip()
            require(all(v.isdecimal() and len(v)<=2 for v in (a,b)) and int(b)<60,
                    DIRECTIONS[key]+" 분과 초를 숫자로 입력하세요. 초는 0~59입니다.")
            values[key]=int(a)*60+int(b)
            values[key+"_on"]=toggle.get()
        return AttendanceToleranceSettings(enabled=self.enabled.get(),auto_allocate=self.allocate.get(),
                                           version=self.old.version,**values)

    def simulate(self):
        cfg=self.read()
        results=self.page.run(lambda:self.simulator.simulate(self.first.get(),self.last.get(),self.site.value(),cfg))
        AttendanceTolerancePreviewDialog.show(self,results)

    def save(self):
        cfg=self.read()
        self.commit("로그인 지점 전체의 자동 판정 기준을 변경합니다.\n"+cfg.label(),
                    lambda:self.api.configure(self.old,cfg,self.reason.get()))
