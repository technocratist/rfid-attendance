"""Read-only explicit approval of the exact immutable plan later revalidated by Service."""
import tkinter as tk
from app.gui.components import button, label
from app.gui.components.dialogs import ModalDialog
from app.gui.components.table import DataTable, TableColumn
from app.gui.styles import WHITE, DANGER, SUCCESS, MUTED
from app.infrastructure.system_clock import local_datetime

ACTIONS={"ADD":"추가","CHANGE":"변경","CANCEL":"취소","KEEP":"유지","PROTECTED":"보호","BLOCKED":"충돌"}
REASONS={"PAST_SCHEDULE":"과거 일정","ATTENDANCE_EXISTS":"실제 출퇴근 기록",
         "DAY_REVIEWED":"근태 검토 완료","EVENT_REVIEWED":"RFID 검토 완료",
         "FINAL_PAYROLL":"확정 급여","SUBSTITUTION_LINKED":"대타 연결",
         "MANUAL_OVERRIDE":"개별 변경·취소 유지","DESIGNATED_OFF":"지정 휴무 유지",
         "MANUAL_MATCH":"수동 일정 일치","MANUAL_REVIEW_REQUIRED":"수동 일정 검토 필요",
         "INTERVAL_CONFLICT":"시간 충돌","AMBIGUOUS_GENERATED":"자동 일정 중복"}

def counts_text(plan):
    return " · ".join(f"{ACTIONS[k]} {plan.counts[k]}건" for k in ACTIONS)

def shift_text(s):
    if s is None:
        return "—"
    a,b=local_datetime(s.start_at),local_datetime(s.end_at)
    end=("익일 " if b.date()>a.date() else "")+b.strftime("%H:%M")
    return f"{a:%H:%M}~{end} / 휴게 {s.planned_break_seconds//60}분"

def preview_rows(plan):
    return tuple((str(i), (c.work_date,ACTIONS[c.action],shift_text(c.before),shift_text(c.after),
                           " / ".join(REASONS.get(r,"검토 필요") for r in c.reasons)))
                 for i,c in enumerate(plan.changes))

class SchedulePreviewDialog(ModalDialog):
    def __init__(self,parent,theme,plan,*,prompt="",read_only=False):
        super().__init__(parent,theme,title="근무 일정 변경 미리보기",cancel_result=False)
        self.plan=plan
        self.resizable(True,True)
        self.rowconfigure(0,weight=1)
        self.body.rowconfigure(3,weight=1)
        self._heading("근무 일정 변경 미리보기",SUCCESS if plan.can_apply else DANGER)
        if prompt:
            self.wrap=max(180,min(700,self.winfo_screenwidth()-140))
            self._message(prompt,row=1)
        summary=counts_text(plan)
        if not plan.can_apply:
            summary+="\n충돌 또는 보호 일정 변경이 포함되어 저장할 수 없습니다."
        label(self.body,theme,summary,bg=WHITE,fg=MUTED if plan.can_apply else DANGER,
              wraplength=max(270,min(740,self.winfo_screenwidth()-140))).grid(row=2,column=0,sticky="ew",padx=12,pady=5)
        self.table=DataTable(self.body,(
            TableColumn("date","근무일",95,70),TableColumn("action","처리",65,50),
            TableColumn("before","변경 전",165,85),TableColumn("after","변경 후",165,85),
            TableColumn("reason","사유",170,90)),height=9)
        self.table.grid(row=3,column=0,sticky="nsew",padx=10,pady=5)
        self.table.set_rows(preview_rows(plan))
        for iid,change in zip(self.table.tree.get_children(),plan.changes):
            if change.action=="BLOCKED":
                self.table.tree.item(iid,tags=("blocked",))
        self.table.tree.tag_configure("blocked",foreground=DANGER,background="#FFF1F2")
        actions=tk.Frame(self.body,bg=WHITE)
        actions.grid(row=4,column=0,sticky="e",padx=12,pady=10)
        self.cancel_button=button(actions,"닫기" if read_only else "취소",self.cancel,variant="secondary")
        self.cancel_button.pack(side="left",padx=5)
        self.accept_button=button(actions,"확인 후 저장",self.accept)
        if not read_only:
            self.accept_button.pack(side="left")
        if not plan.can_apply or read_only:
            self.accept_button.state(["disabled"])
        self.read_only=read_only
        self._default_focus=self.cancel_button

    def accept(self):
        if self.plan.can_apply and not self.read_only:
            self._finish(True)
