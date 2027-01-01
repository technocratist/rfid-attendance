"""Shared daily review and weekly closing window."""
from tkinter import ttk
from app.gui.components.attendance_correction import stamp
from app.gui.components.attendance_decision import Editor, STATES, duration, button, require
from app.services.attendance_confirmation import AttendanceConfirmationService

ACTIONS = {"days":"선택 일자 확정","all":"가능 일자 일괄 확정","release":"선택 일자 해제",
           "week":"주별 확정","unweek":"주별 해제"}


def selection(week, action, dates):
    if action=="all":
        dates = tuple(r.day for r in week.rows if r.term and not r.issues and not r.confirmed)
        action = "days"
    if action in ("week","unweek"):
        dates = ()
    else:
        require(dates,"처리 가능한 날짜를 선택하세요.")
    return action,tuple(dates)


class WeeklyAttendancePage(ttk.Treeview):
    def __init__(self,parent):
        super().__init__(parent,columns=("day","status","time","lock","note"),
                         show="headings",height=7,selectmode="extended")
        for k,title,width in zip(self["columns"],("근무일","판정","배분 시간","확정 상태","검토 사항"),
                                  (122,125,100,100,300)):
            self.heading(k,text=title)
            self.column(k,width=width,stretch=k=="note")
        self.tag_configure("done",foreground="#087349")
        self.tag_configure("wait",foreground="#a43816")

    def display(self,w):
        self.delete(*self.get_children())
        for r in w.rows:
            status = STATES.get(r.saved.get("attendance_status"),"미판정")
            state = "확정" if r.confirmed else "검토 필요" if r.issues else "확정 가능" if r.term else "계약 외"
            self.insert("","end",iid=r.day,values=(r.day,status if r.term else "—",
                duration(sum(r.totals.values())),state," · ".join(r.issues)),
                tags=("wait" if r.issues else "done" if r.confirmed else "open",))
        self.selection_set(w.anchor)


class AttendanceConfirmPanel(Editor):
    def __init__(self,page,item):
        super().__init__(page,item,"근태 확정  ·  일별 검토 및 주별 마감")
        edits = page.service.edits
        self.service = AttendanceConfirmationService(edits.access,now=edits.now)
        self.picker()
        bar = self.line()
        self.anchor = self.calendar(bar,"계약 기준일")
        self.anchor.trace_add("write",lambda *_:self.changed())
        button(bar,"해당 주 조회",lambda:self.guard(self.load_week)).pack(side="left")
        self.summary = self.text()
        self.table = WeeklyAttendancePage(self.body)
        self.table.pack(fill="x",padx=8)
        self.detail = self.text()
        self.table.bind("<<TreeviewSelect>>",lambda _:self.show_day())
        self.event_bar = self.line()
        self.action = self.choice(self.line(),"처리 작업",ACTIONS,20)
        self.text("Ctrl 또는 Shift로 복수 선택 · 일괄 확정은 표시된 주의 확정 가능 일자에만 적용됩니다.\n"
                  "일별 해제 시 해당 주 확정도 해제됩니다. 급여 마감 후에는 급여 정정 절차가 필요합니다.")
        self.changed()
        if item:
            self.guard(self.load_week)

    def changed(self):
        self.week = None
        for child in self.event_bar.winfo_children():
            child.destroy()
        self.table.delete(*self.table.get_children())
        self.detail.configure(text="")
        self.summary.configure(text="직원과 계약 기간 안의 기준일을 선택한 뒤 조회하세요.")

    def load_week(self):
        self.changed()
        w = self.page.run(lambda:self.service.week(self.emp(),self.anchor.get()))
        self.week = w
        self.table.display(w)
        events = {event: f"{stamp(t)} · {outcome} · {quality} · {event[:8]}"
                  for row in w.rows for event,t,outcome,quality in row.events}
        if events:
            self.event = self.choice(self.event_bar,"미해결 태그",events,44)
            button(self.event_bar,"태그 검토 종료",lambda:self.guard(self.review),variant="secondary").pack(side="right")
        t = w.summary
        state = "주 확정" if w.active else "주 확정 가능" if not w.issues else "주 확정 보류"
        self.summary.configure(text=f"{w.first} ~ {w.rows[-1].day}  ·  {state}  ·  배분 {duration(t['seconds'])}"
            f"  ·  근무 {t['worked']}일  결근 {t['absent']}일  휴가 {t['leave']}일  미확정 {t['pending']}일\n"
            +" · ".join(w.issues))
        self.show_day()

    def show_day(self):
        if self.week and self.table.selection():
            row = next(r for r in self.week.rows if r.day==self.table.selection()[0])
            t = row.totals
            self.detail.configure(text=f"{row.day}  정상 {duration(t['NORMAL'])}  대타 {duration(t['SUBSTITUTE'])}"
                f"  추가 {duration(t['EXTRA'])}  ·  "+" / ".join(row.issues))

    def review(self):
        w, key, reason = self.week, self.event.value(), self.reason.get()
        self.commit(self.who.get()+" · "+self.event.get()+
                    "\n누락 보완이 필요하면 먼저 기록을 수정하세요. 이 태그를 추가 처리 없이 검토 종료합니다.",
                    lambda:self.service.review_event(w,key,reason))

    def save(self):
        w = self.week
        require(w and w.employee==self.emp() and w.anchor==self.anchor.get(),"다시 조회하세요.")
        key = self.action.value()
        action, dates = selection(w,key,self.table.selection())
        reason = self.reason.get()
        scope = ", ".join(dates) or f"{w.first} ~ {w.rows[-1].day}"
        if action=="release" and w.active:
            scope += "\n해당 주의 확정도 함께 해제됩니다."
        self.commit(self.who.get()+" · "+ACTIONS[key]+"\n"+scope,lambda:self.service.apply(w,action,reason,dates))
