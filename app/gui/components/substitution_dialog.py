"""Substitution editor. All previews and mutations use the authenticated service."""
import tkinter as tk
from tkinter import ttk

from app.gui.components import label, entry, button, combobox
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.dialogs import ModalDialog, confirm_save
from app.gui.components.schedule_editor import clock, interval
from app.gui.schedule_calendar_policy import duration
from app.gui.styles import WHITE, BLUE, MUTED, DANGER, BLUE_LIGHT
from app.infrastructure.system_clock import local_datetime
from app.models.auth import AuthError
from app.models.employee import WORKPLACES
from app.models.substitution import SubstitutionInput
from app.models.work_schedule import WorkScheduleError, WorkScheduleValidationError
from app.services.substitution_policy import REASONS

ACTIONS = {"register":"대타 등록", "modify":"대타 수정", "replace":"근무자 교체", "cancel":"대타 취소"}


def identity(person):
    if person is None:
        return "직원 정보 없음"
    return f"{person.name} ({person.employee_code})"


def matches(people, text, exclude=None):
    key = text.strip().casefold()
    return tuple(p for p in people if p.status=="ACTIVE" and p.employee_id!=exclude
                 and (key in p.name.casefold() or key in p.employee_code.casefold()))


def remaining(day, coverage):
    spans = " / ".join(interval(day,s.start_at,s.end_at) for s in coverage.remaining)
    return f"원래 근무자 잔여   {spans or '없음'}   ·   순근무 {duration(coverage.remaining_net_seconds)}"


def choice(box, choices, title):
    i = box.current()
    if not 0 <= i < len(choices):
        raise WorkScheduleValidationError(title+" 항목을 선택하세요.")
    return tuple(choices)[i]


class EmployeePicker(tk.Frame):
    """Filter text never becomes an implicit employee selection."""
    def __init__(self, parent, theme, people, on_change):
        super().__init__(parent,bg=WHITE)
        self.people, self.changed, self.exclude = people, on_change, None
        self.keyword = tk.StringVar(self)
        self.field = entry(self,theme,textvariable=self.keyword,width=13)
        self.field.pack(side="left",padx=(0,5))
        self.box = combobox(self,theme,width=32)
        self.box.pack(side="left",fill="x",expand=True)
        self.box.bind("<<ComboboxSelected>>",lambda _:self.changed())
        self.keyword.trace_add("write",lambda *_:self.refresh())
        self.refresh(notify=False)

    def refresh(self, *, exclude=None, notify=True):
        if exclude is not None:
            self.exclude = exclude
        self.options = matches(self.people,self.keyword.get(),self.exclude)
        self.box.configure(values=[identity(p)+"  ·  "+WORKPLACES.get(p.workplace_code,"소속 미지정")
                                   for p in self.options])
        self.box.set("직원 선택" if self.options else "검색 결과 없음")
        if notify:
            self.changed()

    def selected(self):
        i = self.box.current()
        return self.options[i] if 0<=i<len(self.options) else None


class DialogDatePicker(DatePicker):
    def _popup_closed(self, popup):
        super()._popup_closed(popup)
        top = self.winfo_toplevel()
        if top.winfo_viewable() and not top._finished and top.grab_current() is None:
            top.grab_set()


class SubstitutionDialog(ModalDialog):
    def __init__(self, parent, theme, operation, people, day, action="register", row=None, snapshot=None):
        super().__init__(parent,theme,title=ACTIONS[action])
        self.operation, self.people, self.action = operation, people, action
        self.old, self.snapshot = row, snapshot
        self.job = None
        self.busy = False
        self.day = tk.StringVar(self,snapshot.original.work_date if snapshot else day)
        self.times = [tk.StringVar(self) for _ in range(4)]
        self.detail, self.reason = tk.StringVar(self), tk.StringVar(self)
        self.by_id = {p.employee_id:p for p in people}
        self.candidates = ()
        self.new = action=="register"
        self.changing = action in ("register","replace")
        self.resizable(True,True)
        self.rowconfigure(0,weight=1)
        self.body.rowconfigure(0,weight=1)
        self.canvas = tk.Canvas(self.body,bg=WHITE,highlightthickness=0,width=660,height=475)
        self.canvas.grid(row=0,column=0,sticky="nsew")
        scroll = ttk.Scrollbar(self.body,orient="vertical",command=self.canvas.yview)
        scroll.grid(row=0,column=1,sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.form = form = tk.Frame(self.canvas,bg=WHITE)
        window = self.canvas.create_window(0,0,window=form,anchor="nw")
        form.bind("<Configure>",lambda _:self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",lambda e:self.canvas.itemconfigure(window,width=e.width))
        self.bind("<MouseWheel>",lambda e:self.canvas.yview_scroll(-1 if e.delta>0 else 1,"units"))
        form.columnconfigure(1,weight=1)
        def line(caption):
            n = form.grid_size()[1]
            label(form,theme,caption,bg=WHITE,fg=MUTED,width=13).grid(row=n,column=0,sticky="w",padx=10,pady=4)
            frame = tk.Frame(form,bg=WHITE)
            frame.grid(row=n,column=1,sticky="ew",padx=(0,12),pady=4)
            return frame

        if self.new and snapshot is None:
            datebar = line("원래 근무일")
            self.date_picker = DialogDatePicker(datebar,theme,self.day,max_date=lambda:MAX_DATE)
            self.date_picker.pack(side="left")
            label(datebar,theme,"이름·사번 검색 후 목록에서 선택",bg=WHITE,fg=MUTED,font="small").pack(side="left",padx=10)
            self.owner_picker = EmployeePicker(line("원래 근무자"),theme,people,self.reload)
            self.owner_picker.pack(fill="x")
            self.shifts = combobox(line("정상 일정"),theme)
            self.shifts.pack(fill="x")
            self.shifts.bind("<<ComboboxSelected>>",self.choose)
            self._default_focus = self.owner_picker.field
        else:
            orig = snapshot.original
            label(line("원래 근무"),theme,f"{identity(self.by_id.get(orig.employee_id))}   ·   {orig.work_date}   "
                  + interval(orig.work_date,orig.start_at,orig.end_at),bg=WHITE).pack(anchor="w")
            if row:
                label(line("기존 대타"),theme,f"{identity(self.by_id.get(row.employee_id))}   ·   {row.work_date}   "
                      + interval(row.work_date,row.start_at,row.end_at),bg=WHITE).pack(anchor="w")
            else:
                label(line("현재 배정"),theme,remaining(orig.work_date,snapshot.coverage),bg=WHITE,
                      wraplength=470,fg=BLUE).pack(anchor="w")
        if self.changing:
            self.picker = EmployeePicker(line("대타근무자"),theme,people,self.queue)
            self.picker.pack(fill="x")
            if row:
                self.picker.people = tuple(p for p in people if p.employee_id!=row.employee_id)
                self.picker.refresh(exclude=snapshot.original.employee_id,notify=False)
        if action!="cancel":
            loc = line("실제 근무지")
            self.site = combobox(loc,theme,values=WORKPLACES.values(),width=23)
            self.site.pack(side="left",fill="x",expand=True)
            label(loc,theme,"사유",bg=WHITE).pack(side="left",padx=8)
            self.code = combobox(loc,theme,values=REASONS.values(),width=11)
            self.code.pack(side="left")
            for box in (self.code,self.site):
                box.bind("<<ComboboxSelected>>",self.queue)
            entry(line("상세 사유"),theme,textvariable=self.detail).pack(fill="x")
            tip = ("기타는 상세 사유 필수 · 감사 로그에는 상세 사유가 표시되지 않습니다." if self.new
                   else "같은 사유에서 공란은 기존 상세 사유 유지 · 새 사유가 기타이면 상세 입력 필수")
            label(line(""),theme,tip,
                  bg=WHITE,font="small",fg=MUTED).pack(anchor="w")
            daybar = line("대타 시작일")
            self.start_day = combobox(daybar,theme,width=13)
            self.start_day.pack(side="left")
            self.start_day.bind("<<ComboboxSelected>>",self.queue)
            button(daybar,"전체 대체",self.fill_full,variant="secondary",width=10).pack(side="left",padx=6)
            label(daybar,theme,"퇴근이 이르면 익일",font="small",bg=WHITE,fg=MUTED).pack(side="left")
            timebar = line("시간  HH:MM")
            for i,caption in enumerate(("출근","퇴근","휴게 시작","휴게 종료")):
                timebar.columnconfigure(i,weight=1)
                label(timebar,theme,caption,bg=WHITE,font="small").grid(row=0,column=i,sticky="w")
                entry(timebar,theme,textvariable=self.times[i],width=8).grid(row=1,column=i,sticky="ew",padx=(0,4))
            if row:
                self.site.set(WORKPLACES.get(row.workplace_code,""))
                self.code.set(REASONS.get(row.reason_code,""))
                self.set_times(row)
        if not self.new:
            self._default_focus = entry(line("변경 사유 *"),theme,textvariable=self.reason)
            self._default_focus.pack(fill="x")
        self.summary = label(self.body,theme,"",bg=BLUE_LIGHT,fg=BLUE,padx=12,pady=8,
                             wraplength=620,font="small")
        self.summary.grid(row=1,column=0,columnspan=2,sticky="ew")
        footer = tk.Frame(self.body,bg=WHITE)
        footer.grid(row=2,column=0,columnspan=2,sticky="ew",pady=6,padx=8)
        self.save = button(footer,ACTIONS[action],self.submit,variant="danger" if action=="cancel" else "primary")
        self.save.pack(side="right")
        button(footer,"닫기",self.cancel,variant="secondary",width=7).pack(side="right",padx=5)
        label(footer,theme,"저장 시 해당 일정에만 적용됩니다.",bg=WHITE,fg=MUTED,font="small").pack(side="left")
        if self.new and snapshot is not None:
            owner = self.by_id[snapshot.original.employee_id]
            self.site.set(WORKPLACES.get(owner.workplace_code,""))
            self.picker.refresh(exclude=owner.employee_id,notify=False)
            self._default_focus = self.picker.field
            self.set_times(snapshot.original)
            # A split assignment starts with the first gap. Do not copy a
            # break outside that gap or presume an unknown legacy interval.
            if snapshot.active and snapshot.coverage.remaining:
                gap = snapshot.coverage.remaining[0]
                self.start_day.set(local_datetime(gap.start_at).date().isoformat())
                pause = next((s for s in snapshot.coverage.remaining_breaks
                              if gap.start_at<=s.start_at<s.end_at<=gap.end_at and s.seconds<gap.seconds),None)
                for var,value in zip(self.times,(gap.start_at,gap.end_at,
                                    pause.start_at if pause else None,pause.end_at if pause else None)):
                    var.set(clock(value))
        elif self.new:
            self.day.trace_add("write",self.reload)
            self.shifts.set("근무일과 원래 근무자를 선택하세요.")
        for var in (*self.times,self.detail,self.reason):
            var.trace_add("write",self.queue)
        self.queue()

    def _position(self):
        self.update_idletasks()
        height = min(self.winfo_screenheight()-210,self.canvas.bbox("all")[3]+8)
        self.canvas.configure(width=min(self.winfo_screenwidth()-60,max(660,self.canvas.winfo_reqwidth(),
                              self.form.winfo_reqwidth())),
                              height=max(120,height))
        super()._position()

    def destroy(self):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        super().destroy()

    def notice(self, text, ok=False):
        if self._finished or not self.winfo_exists():
            return
        self.summary.configure(text=text,fg=BLUE if ok else DANGER)
        self.save.state(["!disabled" if ok else "disabled"])

    def reload(self,*_):
        self.snapshot = None
        self.candidates = ()
        self.shifts.configure(values=())
        self.shifts.set("")
        self.site.set("")
        self.picker.refresh(exclude="",notify=False)
        for var in self.times:
            var.set("")
        self.start_day.set("")
        self.start_day.configure(values=())
        person = self.owner_picker.selected()
        if not person or not self.day.get():
            self.shifts.set("근무일과 원래 근무자를 선택하세요.")
            return
        self.picker.refresh(exclude=person.employee_id,notify=False)
        self.site.set(WORKPLACES.get(person.workplace_code,""))
        try:
            self.candidates = self.operation("originals",person.employee_id,self.day.get())
        except AuthError:
            self.cancel()
            return
        except Exception:
            self.shifts.set("조회 실패 · 다시 선택하세요.")
            return
        self.shifts.configure(values=[interval(r.work_date,r.start_at,r.end_at)+
                              f"   ·   휴게 {r.planned_break_seconds//60}분" for r in self.candidates])
        if len(self.candidates)==1:
            self.shifts.current(0)
            self.choose()
        else:
            self.shifts.set("정상 일정 선택" if self.candidates else "해당 날짜에 정상 근무 일정이 없습니다.")

    def choose(self,*_):
        self.snapshot = None
        self.notice("정상 일정을 확인하세요.")
        try:
            row = choice(self.shifts,self.candidates,"정상 일정")
            self.snapshot = self.operation("load",row.schedule_id)
            if self.snapshot.original.employee_id!=self.owner_picker.selected().employee_id or self.snapshot.original.work_date!=self.day.get():
                self.snapshot = None
                self.notice("일정이 변경되었습니다. 다시 조회하세요.")
                return
            self.fill_full()
        except AuthError:
            self.cancel()
        except WorkScheduleError as exc:
            self.notice(str(exc))
        except Exception:
            self.notice("정상 일정을 불러오지 못했습니다. 다시 조회하세요.")

    def set_times(self,row):
        orig = self.snapshot.original
        days = [orig.work_date]
        last = local_datetime(orig.end_at-1).date().isoformat()
        if last!=orig.work_date:
            days.append(last)
        self.start_day.configure(values=days)
        self.start_day.set(row.work_date)
        for var,t in zip(self.times,(row.start_at,row.end_at,row.break_start_at,row.break_end_at)):
            var.set(clock(t))

    def fill_full(self):
        if self.snapshot:
            self.set_times(self.snapshot.original)
            self.queue()

    def queue(self,*_):
        if self._finished or self.busy:
            return
        if self.job is not None:
            self.after_cancel(self.job)
        self.save.state(["disabled"])
        self.job = self.after(220,self.preview)

    def prepare(self):
        if not self.snapshot:
            raise WorkScheduleValidationError("원래 근무자와 정상 일정을 선택하세요.")
        if self.action=="cancel":
            return None, "선택한 대타 배정만 취소합니다. 다른 배정은 유지됩니다."
        person = self.picker.selected() if self.changing else self.by_id.get(self.old.employee_id)
        if not person:
            raise WorkScheduleValidationError(remaining(self.day.get(),self.snapshot.coverage)+"\n대타근무자를 선택하세요.")
        start,end,pause,resume = (v.get().strip() for v in self.times)
        if not start or not end or not self.start_day.get():
            raise WorkScheduleValidationError("대타 시작일과 출퇴근 시각을 입력하세요.")
        cmd = SubstitutionInput(person.employee_id,choice(self.site,WORKPLACES,"근무지"),
                                choice(self.code,REASONS,"사유"),self.detail.get(),
                                start,end,pause,resume,self.start_day.get())
        result = self.operation("preview",self.snapshot,cmd,substitution_id=self.old.substitution_id if self.old else None)
        span = interval(cmd.work_date,result.schedule.start_at,result.schedule.end_at)
        text = (f"{'전체' if result.full_interval else '일부'} 대체   ·   {cmd.work_date}  {span}   ·   "
                f"휴게 {duration(result.schedule.planned_break_seconds)}   ·   대타 순근무 {duration(result.net_seconds)}")
        return cmd,text+"\n"+remaining(self.day.get(),result.coverage)

    def preview(self):
        self.job = None
        if self._finished or self.busy:
            return
        try:
            _, text = self.prepare()
            ready = self.new or bool(self.reason.get().strip())
            self.notice(text if ready else text+"\n변경 사유를 입력하세요.",ready)
        except AuthError:
            self.cancel()
        except WorkScheduleError as exc:
            self.notice(str(exc))
        except Exception:
            self.notice("미리보기 실패 · 근무 일정과 연결 상태를 확인하세요.")

    def submit(self):
        if self._finished or self.busy or self.save.instate(["disabled"]):
            return
        self.busy = True
        try:
            cmd, text = self.prepare()
            reason = self.reason.get().strip()
            if not self.new and not reason:
                self.notice("변경 사유를 입력하세요.")
                return
            orig = self.snapshot.original
            name = identity(self.by_id.get(orig.employee_id))
            target = identity(self.by_id.get(cmd.employee_id if cmd else self.old.employee_id))
            prompt = f"{ACTIONS[self.action]} · {name} → {target}\n"
            if cmd:
                prompt += WORKPLACES[cmd.workplace_code]+"\n"
            else:
                prompt += self.old.work_date+" "+interval(self.old.work_date,self.old.start_at,self.old.end_at)+"\n"
            if not confirm_save(self,self.theme,prompt+text+"\n저장하시겠습니까?"):
                return
            if self._finished or not self.winfo_exists():
                return
            if self.new:
                self.operation("register",self.snapshot,cmd)
            else:
                args = (cmd,) if cmd else ()
                self.operation(self.action,self.snapshot,self.old.substitution_id,*args,reason=reason)
            self._finish(True)
        except AuthError:
            self.cancel()
        except WorkScheduleError as exc:
            self.notice(str(exc))
        except Exception:
            self.notice("저장 결과를 확인할 수 없습니다. 목록을 다시 조회하세요.")
        finally:
            self.busy = False
