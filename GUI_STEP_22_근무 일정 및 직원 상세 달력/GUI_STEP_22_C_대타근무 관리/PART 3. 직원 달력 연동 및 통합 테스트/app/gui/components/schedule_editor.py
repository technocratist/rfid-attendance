"""Shared one-day schedule editor. No transaction is held during user input."""
import tkinter as tk
from app.gui.components.dialogs import ModalDialog, confirm_save
from app.gui.components import label, button, entry, combobox
from app.gui.components.table import DataTable, TableColumn
from app.gui.styles import WHITE, MUTED, DANGER, BLUE
from app.infrastructure.system_clock import local_datetime
from app.models.auth import AuthError
from app.models.work_schedule import WorkScheduleError
from app.services.schedule_editor_service import shift_input

TITLES = {"ADD":"일정 추가","EDIT":"수정 저장","CANCEL":"일정 취소","RESTORE":"복원",
          "OFF":"휴무 지정","CLEAR_OFF":"휴무 해제"}


def clock(value):
    return "" if value is None else local_datetime(value).strftime("%H:%M")


def interval(day, start, end):
    def text(value):
        return ("익일 " if local_datetime(value).date().isoformat()!=day else "") + clock(value)
    return text(start)+" ~ "+text(end)


def summary(row, linked=False):
    pause = (interval(row.work_date,row.break_start_at,row.break_end_at) if row.break_start_at is not None
             else f"{row.planned_break_seconds//60}분 (구간 미상)" if row.planned_break_seconds else "—")
    return ("예정" if row.status=="PLANNED" else "취소",
            "정상" if row.schedule_kind=="CONTRACTED" else "대타" if linked else "추가",
            interval(row.work_date,row.start_at,row.end_at),pause,
            {"MANUAL":"수동","GENERATED":"자동","LEGACY":"기존"}[row.source])


def eligible(snapshot,row):
    return bool(snapshot and snapshot.can_substitute and not snapshot.blocked
                and snapshot.day_type!="OFF" and row and row in snapshot.rows
                and row.employee_id==snapshot.employee_id and row.work_date==snapshot.work_date
                and row.status=="PLANNED" and row.schedule_kind=="CONTRACTED")


class ScheduleEditorDialog(ModalDialog):
    def __init__(self,parent,theme,operation,day,people,selected=None,*,substitution_operation=None):
        super().__init__(parent,theme,title="일정 설정")
        self.operation,self.day,self.people = operation,day,people
        self.snapshot = None
        self.substitution_operation = substitution_operation
        self.quick = None
        self.inputs = [tk.StringVar(self) for _ in range(4)]
        self.reason = tk.StringVar(self)
        body=self.body
        def line(i):
            frame=tk.Frame(body,bg=WHITE)
            frame.grid(row=i,column=0,sticky="ew",padx=14,pady=5)
            return frame
        header=line(0)
        label(header,theme,day+"  ·  이 날짜에만 적용",font="card",bg=WHITE).pack(side="left")
        button(header,"다시 조회",self.reload,variant="secondary").pack(side="right")
        person=line(1)
        label(person,theme,"직원",bg=WHITE).pack(side="left",padx=(0,8))
        self.picker=combobox(person,theme,values=[f"{e.name} ({e.employee_code})" for e in people],width=24)
        self.picker.pack(side="left")
        self.picker.current(next((i for i,e in enumerate(people) if e.employee_id==selected),0))
        if len(people)==1:self.picker.state(["disabled"])
        self.picker.bind("<<ComboboxSelected>>",self.reload)
        self.status=label(person,theme,"",bg=WHITE,fg=BLUE)
        self.status.pack(side="left",padx=8)
        button(person,"새 구간 입력",self.new_shift,variant="secondary").pack(side="right")
        self.table=DataTable(line(2),tuple(TableColumn(*c) for c in (
            ("state","상태",65,45),("kind","유형",65,45),("work","근무 구간",185,110),
            ("pause","휴게 구간",185,110),("origin","출처",65,45))),height=4)
        self.table.pack(fill="x")
        self.table.tree.bind("<<TreeviewSelect>>",self.choose)
        fields=line(3)
        self.entries=[]
        for i,variable in enumerate(self.inputs):
            label(fields,theme,("출근","퇴근","휴게 시작","휴게 종료")[i],bg=WHITE).grid(row=0,column=i,sticky="w")
            field=entry(fields,theme,textvariable=variable,width=10)
            field.grid(row=1,column=i,sticky="ew",padx=(0,5))
            fields.columnconfigure(i,weight=1)
            self.entries.append(field)
        self.kind=combobox(fields,theme,values=("정상","추가"),width=7)
        self.kind.grid(row=1,column=4)
        self.kind.current(0)
        label(fields,theme,"유형",bg=WHITE).grid(row=0,column=4,sticky="w")
        label(line(4),theme,"HH:MM 입력 · 퇴근이 출근보다 이르면 익일 · 휴게가 없으면 두 칸 모두 비우세요.",
              font="small",fg=MUTED,bg=WHITE).pack(anchor="w")
        reason=line(5)
        label(reason,theme,"변경 사유 *",bg=WHITE).pack(side="left",padx=(0,8))
        entry(reason,theme,textvariable=self.reason).pack(side="left",fill="x",expand=True)
        self.notice=label(line(6),theme,"",bg=WHITE,fg=DANGER,wraplength=560)
        self.notice.pack(anchor="w")
        actions=line(7)
        self.buttons={}
        for key in TITLES:
            b=button(actions,TITLES[key],lambda k=key:self.submit(k),width=8,
                     variant="primary" if key in ("ADD","EDIT") else "secondary")
            b.pack(side="left",padx=(0,3))
            self.buttons[key]=b
        footer=line(8)
        label(footer,theme,"반복 근무 패턴과 RFID 기록은 변경되지 않습니다.",font="small",fg=MUTED,bg=WHITE).pack(side="left")
        button(footer,"닫기",self.cancel,variant="secondary").pack(side="right")
        if substitution_operation is not None:
            self.quick = button(footer,"대타 등록",self.quick_register,width=10)
            self.quick.pack(side="right",padx=4)
            self.quick.state(["disabled"])
        self._default_focus=self.entries[0]

    def reload(self,event=None):
        self.snapshot=None
        self.table.set_rows(())
        self.reason.set("")
        self.status.configure(text="")
        self.choose()
        try:
            if self.picker.current()<0:
                self.notice.configure(text="직원을 선택하세요.")
                return False
            eid=self.people[self.picker.current()].employee_id
            self.snapshot=self.operation("load_day",eid,self.day)
        except AuthError:
            self.cancel()
            return False
        except WorkScheduleError as exc:
            self.notice.configure(text=str(exc))
            return False
        except Exception:
            self.notice.configure(text="일정을 불러오지 못했습니다. 다시 조회하세요.")
            return False
        state=self.snapshot
        self.table.set_rows((s.schedule_id,summary(s,s.schedule_id in state.linked or s.schedule_id in state.cancelled_substitutes)) for s in state.rows)
        self.status.configure(text="지정 휴무" if state.day_type=="OFF" else
                              f"예정 {sum(s.status=='PLANNED' for s in state.rows)}건")
        self.choose()
        return True

    def new_shift(self):
        ids=self.table.selected_ids()
        if ids:self.table.tree.selection_remove(*ids)
        self.choose()
        self.entries[0].focus_set()

    def selected(self):
        ids=self.table.selected_ids()
        if not self.snapshot or not ids:return None
        return next((s for s in self.snapshot.rows if s.schedule_id==ids[0]),None)

    def choose(self,event=None):
        snap=self.snapshot
        row=self.selected()
        for v,key in zip(self.inputs,("start_at","end_at","break_start_at","break_end_at")):
            v.set(clock(getattr(row,key,None)))
        self.kind.current(int(bool(row and row.schedule_kind=="EXTRA")))
        self.kind.configure(state="disabled" if row else "readonly")
        enabled=set()
        if snap and not snap.blocked:
            if snap.day_type=="OFF":
                enabled.add("CLEAR_OFF")
            else:
                enabled.add("OFF")
                if not row:enabled.add("ADD")
                if row and row.status=="PLANNED":
                    enabled.update(("EDIT","CANCEL"))
                elif row and row.source=="MANUAL" and row.schedule_id not in snap.cancelled_substitutes:
                    enabled.add("RESTORE")
        if snap and snap.linked:
            enabled.discard("OFF")
            if row and row.schedule_id in snap.linked:
                enabled.difference_update(("EDIT","CANCEL"))
        if self.quick is not None:
            self.quick.state(["!disabled" if eligible(snap,row) else "disabled"])
        for key,b in self.buttons.items():
            b.state(["!disabled" if key in enabled else "disabled"])
        hint="목록에서 일정을 선택하면 수정·취소하거나 복원할 수 있습니다."
        if row and row.planned_break_seconds and row.break_start_at is None:
            hint="기존 휴게 구간 미상 · 수정 시 실제 예정 휴게 구간을 입력하세요."
        if snap and snap.day_type=="OFF":hint="휴무 해제 후 필요한 취소 일정을 개별 복원하세요."
        if snap and snap.linked:
            hint="대타 연결 일정은 대타근무 관리에서 변경하세요. 남은 정상 구간에는 추가 배정할 수 있습니다."
        self.notice.configure(text=(snap.blocked or hint) if snap else "")

    def quick_register(self):
        row = self.selected()
        if self._finished or not self.substitution_operation or not eligible(self.snapshot,row):
            return False
        from app.gui.components.substitution_dialog import SubstitutionDialog
        try:
            snap = self.substitution_operation("load",row.schedule_id)
            if snap.original != row or snap.original.work_date != self.day:
                self.notice.configure(text="일정이 변경되었습니다. 다시 조회하세요.")
                return False
            if not snap.coverage.remaining:
                self.notice.configure(text="이미 전체 대체된 일정입니다. 대타근무 관리에서 변경하세요.")
                return False
            people = self.substitution_operation("people")
            if not any(p.employee_id==row.employee_id and p.status=="ACTIVE" for p in people):
                self.notice.configure(text="원래 근무자의 재직 상태를 확인하세요.")
                return False
            dialog = SubstitutionDialog(self,self.theme,self.substitution_operation,people,self.day,snapshot=snap)
            if not dialog.show():
                return False
            self._finish(True)
            return True
        except AuthError:
            self.cancel()
        except WorkScheduleError as exc:
            self.notice.configure(text=str(exc))
        return False

    def submit(self,key):
        snap=self.snapshot
        if not snap or self.buttons[key].instate(["disabled"]):return
        row=self.selected()
        reason=self.reason.get().strip()
        index=self.picker.current()
        if index<0 or self.people[index].employee_id!=snap.employee_id:
            self.notice.configure(text="선택한 직원을 다시 조회하세요.")
            return
        if not reason:
            self.notice.configure(text="변경 사유를 입력하세요.")
            return
        args={}
        if key in ("EDIT","CANCEL","RESTORE"):
            if not row:return
            args["schedule_id"]=row.schedule_id
        prompt=f"{self.picker.get()} · {self.day}\n{TITLES[key]}"
        try:
            if key in ("ADD","EDIT"):
                args.update(zip(("start","end","pause","resume"),(v.get() for v in self.inputs)))
                args["kind"]="EXTRA" if self.kind.current()==1 else "CONTRACTED"
                data=shift_input(self.day,snap.term_id,**{k:v for k,v in args.items() if k!="schedule_id"})
                prompt+=" · "+interval(self.day,data.start_at,data.end_at)+f" · 휴게 {data.planned_break_seconds//60}분"
            elif key=="OFF":
                prompt+=f" · 이날 시작하는 예정 일정 {sum(s.status=='PLANNED' for s in snap.rows)}건이 취소됩니다."
            elif key=="CLEAR_OFF":
                prompt+=" · 취소된 일정은 별도로 복원하세요."
            elif row:
                prompt+=" · "+summary(row)[2]
            if not confirm_save(self,self.theme,prompt+"\n이 날짜에만 적용하시겠습니까?"):return
            if self._finished or not self.winfo_exists():return
            self.operation("change",snap,key,reason,**args)
        except AuthError:
            self.cancel()
            return
        except WorkScheduleError as exc:
            self.notice.configure(text=str(exc))
            return
        except Exception:
            self.notice.configure(text="저장 결과를 확인할 수 없습니다. 다시 조회하세요.")
            return
        self._finish(True)
