"""STEP 22-A: branch-scoped contract schedule generation / extension.
Each employee is an independent atomic Service operation. Tk processes one
employee per callback, so cancellation/logout cannot leave a queued write.
"""
import tkinter as tk
from datetime import timedelta
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.components import button, label, panel
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.dialogs import confirm_save
from app.gui.components.table import DataTable, TableColumn
from app.gui.components.schedule_preview import SchedulePreviewDialog, ACTIONS
from app.gui.styles import WHITE, MUTED, DANGER, SUCCESS
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.work_schedule import WorkScheduleError
from app.services.schedule_generation_policy import date_range

COLUMNS=(TableColumn("code","사번",85,65),TableColumn("name","이름",118,85),
         *(TableColumn(k,ACTIONS[k],68,48,anchor="e") for k in ACTIONS),
         TableColumn("result","처리 결과",230,120))

class SchedulesPage(PlaceholderPage):
    def __init__(self,parent,theme,spec,navigate,*,operation=None,authorize=None):
        self.operation,self.authorize=operation,authorize
        if operation is None:
            super().__init__(parent,theme,spec,navigate)
            return
        BasePage.__init__(self,parent,theme,spec,navigate)
        self._visible=False
        self._job=None
        self._generation=0
        self._phase=None
        self._targets=()
        self._plans={}
        self._result={}
        self._period=None
        self._queue=[]
        self._confirmed=False
        self.columnconfigure(0,weight=1)
        self.rowconfigure(2,weight=1)
        filters=panel(self)
        filters.grid(row=0,column=0,sticky="ew")
        filters.columnconfigure(1,weight=1)
        filters.columnconfigure(3,weight=1)
        today=today_kst()
        self.start=tk.StringVar(self,today.isoformat())
        self.end=tk.StringVar(self,(today+timedelta(days=30)).isoformat())
        self.pickers=[]
        for col,title,var in ((0,"시작일",self.start),(2,"종료일",self.end)):
            label(filters,theme,title,bg=WHITE).grid(row=0,column=col,padx=6,pady=6)
            picker=DatePicker(filters,theme,var,title=title+" 선택",
                              max_date=lambda:MAX_DATE,before_open=self._before_calendar)
            picker.grid(row=0,column=col+1,sticky="ew",padx=6,pady=6)
            self.pickers.append(picker)
        label(filters,theme,"현재 지점 전체 직원 · 최대 366일 · 기간은 양끝 날짜 포함",
              bg=WHITE,font="small",fg=MUTED).grid(row=1,column=0,columnspan=4,sticky="w",padx=8)
        controls=tk.Frame(filters,bg=WHITE)
        controls.grid(row=2,column=0,columnspan=4,sticky="ew",padx=6,pady=8)
        self.preview_button=button(controls,"일정 생성 미리보기",self.preview)
        self.preview_button.pack(side="left")
        self.apply_button=button(controls,"확인된 일정 생성",self.apply,variant="secondary")
        self.apply_button.pack(side="left",padx=5)
        self.stop_button=button(controls,"나머지 중단",self.stop,variant="secondary")
        self.stop_button.pack(side="left",padx=5)
        self.detail_button=button(controls,"선택 직원 상세",self.detail,variant="secondary")
        self.detail_button.pack(side="right")
        self.message=label(self,theme,"",font="body",fg=MUTED)
        self.message.grid(row=1,column=0,sticky="ew",pady=5)
        self.table=DataTable(self,COLUMNS,height=10)
        self.table.grid(row=2,column=0,sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._buttons(),add="+")
        self.table.tree.bind("<Double-1>",lambda _e:self.detail())
        self._traces=[(v,v.trace_add("write",self._changed)) for v in (self.start,self.end)]
        self._buttons()

    def _before_calendar(self,picker):
        if not self._visible or self._phase:
            return False
        try: self.authorize()
        except AuthError: return False
        for p in self.pickers:
            if p is not picker:p.close()
        return True

    def _buttons(self):
        busy=bool(self._phase)
        for p in self.pickers:
            for w in (p.field,p.arrow):w.state(["disabled" if busy else "!disabled"])
        selected=self.table.selected_ids()
        for widget,enabled in (
            (self.preview_button,self._visible and not busy),
            (self.apply_button,self._visible and not busy and self._confirmed and bool(self._eligible())),
            (self.stop_button,busy),
            (self.detail_button,self._visible and not busy and bool(selected and selected[0] in self._plans))):
            widget.state(["!disabled" if enabled else "disabled"])

    def _eligible(self):
        return [i for i,_,_ in self._targets if i in self._plans and self._plans[i].can_apply
                and any(self._plans[i].counts[k] for k in ("ADD","CHANGE","CANCEL"))]

    def _render(self):
        rows=[]
        for ident,code,name in self._targets:
            p=self._plans.get(ident)
            rows.append((ident,(code,name,*(p.counts[k] if p else "—" for k in ACTIONS),self._result.get(ident,"대기"))))
        self.table.set_rows(rows)
        self._buttons()

    def _changed(self,*_):
        if not self._phase:
            self._confirmed=False
            self._targets=()
            self._plans.clear()
            self._result.clear()
            self._period=None
            self._render()
            self.message.configure(text="기간 변경 · 미리보기를 다시 실행하세요.",fg=MUTED)

    def preview(self):
        if not self._visible or self._phase:
            return False
        self._confirmed=False
        self._targets=()
        self._plans.clear()
        self._result.clear()
        self._period=None
        self._render()
        try:
            self.authorize()
            period=(self.start.get(),self.end.get())
            date_range(*period)
            targets=self.operation("targets",*period)
        except AuthError:
            return False
        except WorkScheduleError as exc:
            self.message.configure(text=str(exc),fg=DANGER)
            return False
        except Exception:
            self.message.configure(text="근무 일정 대상 조회 실패",fg=DANGER)
            return False
        self._period=period
        self._targets=targets
        self._queue=[i for i,_,_ in targets]
        self._phase="preview"
        self._render()
        self._schedule()
        return True

    def apply(self):
        if not self._visible or self._phase or not self._confirmed:
            return False
        eligible=self._eligible()
        if not eligible:return False
        period=self._period
        generation=self._generation
        if not confirm_save(self,self.theme,f"{period[0]} ~ {period[1]}\n변경 가능한 {len(eligible)}명의 일정만 생성·변경합니다.\n충돌 직원 제외, 이후 직원은 독립 처리됩니다. 진행하시겠습니까?"):
            return False
        if not self._visible or self._phase or not self._confirmed or generation!=self._generation or period!=self._period:
            return False
        try:self.authorize()
        except AuthError:return False
        self._confirmed=False
        self._queue=eligible
        self._phase="apply"
        self._render()
        self._schedule()
        return True

    def _schedule(self):
        token=self._generation
        self._job=self.after(1,lambda:self._step(token))

    def _step(self,token):
        self._job=None
        if token!=self._generation or not self._visible or not self._phase:return
        if not self._queue:
            phase,self._phase=self._phase,None
            self._confirmed=phase=="preview"
            if phase=="preview":
                text=f"미리보기 완료 · {len(self._eligible())}명 변경 가능 / 전체 {len(self._targets)}명"
            else:
                ok=sum(v.startswith("완료") for v in self._result.values())
                fail=sum(v.startswith("실패") for v in self._result.values())
                blocked=sum(v.startswith("충돌") for v in self._result.values())
                unchanged=sum(v=="변경 없음" for v in self._result.values())
                text=f"일정 처리 완료 · 성공 {ok}명 / 실패 {fail}명 / 충돌 {blocked}명 / 변경 없음 {unchanged}명"
            self.message.configure(text=text,fg=DANGER if phase=="apply" and (fail or blocked) else SUCCESS)
            self._render()
            return
        ident=self._queue.pop(0)
        phase=self._phase
        try:
            self.authorize()
            if phase=="preview":
                p=self.operation("preview",ident,*self._period)
                self._plans[ident]=p
                self._result[ident]=("충돌 · 검토 필요" if not p.can_apply else
                    "변경 예정" if any(p.counts[k] for k in ("ADD","CHANGE","CANCEL")) else "변경 없음")
            else:
                r=self.operation("apply",ident,*self._period,expected=self._plans[ident])
                self._result[ident]=f"완료 · 생성 {len(r.created_ids)} / 취소 {len(r.cancelled_ids)}"
        except AuthError:
            self.stop()
            return
        except WorkScheduleError as exc:
            self._result[ident]="실패 · "+str(exc)
        except Exception:
            self._result[ident]="실패 · 조회/저장 상태 재확인"
        if not self._visible or token!=self._generation or not self._phase:return
        self.message.configure(text=f"{'미리보기' if phase=='preview' else '저장'} 진행 중 · 남은 직원 {len(self._queue)}명",fg=MUTED)
        self._render()
        self._schedule()

    def detail(self):
        if not self._visible or self._phase:return False
        ids=self.table.selected_ids()
        if not ids or ids[0] not in self._plans:return False
        try:self.authorize()
        except AuthError:return False
        SchedulePreviewDialog(self,self.theme,self._plans[ids[0]],read_only=True).show()
        return True

    def stop(self):
        self._generation+=1
        if self._job is not None:
            self.after_cancel(self._job)
            self._job=None
        for ident in self._queue:self._result[ident]="중단 · 미처리"
        self._queue=[]
        self._phase=None
        self._confirmed=False
        if self._visible:
            self._render()
            self.message.configure(text="중단됨 · 이미 완료된 직원은 보존됩니다. 다시 미리보기 하세요.",fg=MUTED)

    def on_show(self):
        if self.operation is None:return
        self._visible=True
        self._changed()

    def on_hide(self):
        if self.operation is None:return
        self._visible=False
        self.stop()
        for p in self.pickers:p.close()
        self._targets=()
        self._plans.clear()
        self._result.clear()
        self._period=None
        self._render()

    def on_close(self):
        if self.operation is not None:self.on_hide()

    def destroy(self):
        if self.operation is not None:
            self.on_hide()
            for v,trace in self._traces:v.trace_remove("write",trace)
        super().destroy()
