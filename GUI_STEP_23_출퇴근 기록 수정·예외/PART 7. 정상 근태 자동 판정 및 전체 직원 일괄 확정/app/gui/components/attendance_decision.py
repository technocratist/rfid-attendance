"""Administrative day, leave and allocation editors."""
import tkinter as tk
from tkinter import messagebox,ttk

from app.gui.components import button,label,entry,combobox
from app.gui.components.date_picker import DatePicker,MAX_DATE
from app.gui.components.attendance_correction import stamp,parse,duration
from app.gui.styles import WHITE,MUTED,BLUE,DANGER
from app.models.auth import AuthError
from app.models.work_schedule import WorkScheduleError
from app.services.attendance_decision import (AttendanceJudgmentService,LeaveService,WorkAllocationService,
    Portion,LEAVES,STATES,CorrectionError,require)

KINDS={"NORMAL":"정상","SUBSTITUTE":"대타","EXTRA":"추가"}
COUNTS={None:"미결정",1:"인정",0:"미인정"}
APPROVAL={"PENDING":"신청","APPROVED":"승인","CANCELLED":"취소"}


def seconds(text):
    pieces=text.strip().split(":")
    require(len(pieces) in (2,3) and all(x.isdigit() and len(x)<=2 for x in pieces)
            and all(int(x)<60 for x in pieces[1:]),"시간량은 시:분 또는 시:분:초로 입력하세요.")
    return int(pieces[0])*3600+int(pieces[1])*60+(int(pieces[2]) if len(pieces)==3 else 0)


def plan_text(p):
    return KINDS[p.kind]+"  "+" / ".join(stamp(s.start_at)+" ~ "+stamp(s.end_at) for s in p.segments)


class Editor(tk.Toplevel):
    def __init__(self,page,item,title):
        super().__init__(page)
        self.page,self.theme,self.item=page,page.theme,item
        self.title(title)
        self.transient(page.winfo_toplevel())
        self.geometry(f"{min(890,self.winfo_screenwidth()-60)}x{min(700,self.winfo_screenheight()-90)}")
        self.configure(bg=WHITE)
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.bind("<Escape>",lambda e:self.close())
        self.body=tk.Frame(self,bg=WHITE)
        self.body.pack(fill="both",expand=True,padx=16,pady=12)
        self.error=label(self,self.theme,bg=WHITE,fg=DANGER,wraplength=740)
        self.error.pack(fill="x",padx=16)
        bar=self.line(self)
        label(bar,self.theme,"처리 사유 *",bg=WHITE).pack(side="left")
        self.reason=entry(bar,self.theme,width=22)
        self.reason.pack(side="left",fill="x",expand=True,padx=8)
        button(bar,"닫기",self.close,variant="secondary",width=6).pack(side="right")
        self.save_button=button(bar,"저장",lambda:self.guard(self.save),width=7)
        self.save_button.pack(side="right",padx=4)
        self.bar=bar
        self.update_idletasks()
        self.grab_set()

    def line(self,parent=None):
        box=tk.Frame(parent or self.body,bg=WHITE)
        box.pack(fill="x",pady=5,padx=8)
        return box

    def text(self,text="",fg=MUTED):
        w=label(self.body,self.theme,text,bg=WHITE,fg=fg,wraplength=770)
        w.pack(fill="x",padx=8,pady=4)
        return w

    def choice(self,bar,title,options,width=13):
        label(bar,self.theme,title,bg=WHITE).pack(side="left",padx=4)
        w=combobox(bar,self.theme,values=options.values(),width=width)
        w.pack(side="left",padx=4)
        w.current(0)
        w.value=lambda:list(options)[w.current()]
        w.choose=lambda key:w.current(list(options).index(key))
        return w

    def picker(self):
        bar=self.line()
        self.find=entry(bar,self.theme,width=14)
        self.find.pack(side="left")
        self.who=combobox(bar,self.theme,width=20)
        self.who.pack(side="right",fill="x",expand=True,padx=8)
        def search():
            q=self.find.get().strip().casefold()
            self.people=[p for p in self.page.people if q in p.title.casefold()]
            self.who.configure(values=[p.title for p in self.people])
            self.who.set("")
            if len(self.people)==1:
                self.who.current(0)
            self.changed()
        button(bar,"직원 검색",lambda:self.guard(search),variant="secondary",width=10).pack(side="left")
        self.people=list(self.page.people)
        self.who.configure(values=[p.title for p in self.people])
        self.who.bind("<<ComboboxSelected>>",lambda e:self.guard(self.changed))
        if self.item:
            self.who.current(self.people.index(self.item.person))

    def emp(self):
        require(self.who.current()>=0,"직원을 선택하세요.")
        return self.people[self.who.current()].key

    def calendar(self,bar,title,future=False):
        label(bar,self.theme,title,bg=WHITE).pack(side="left")
        v=tk.StringVar(self,self.item.day if self.item else self.page.today().isoformat())
        DatePicker(bar,self.theme,v,title=title,max_date=(lambda:MAX_DATE) if future else self.page.today).pack(
            side="left",fill="x",expand=True,padx=6)
        return v

    def guard(self,callback):
        try:
            self.error.configure(text="")
            return callback()
        except AuthError:
            self.close()
        except (CorrectionError,WorkScheduleError) as exc:
            self.error.configure(text=str(exc))
        except Exception:
            if self.winfo_exists():
                self.error.configure(text="처리 결과를 확인할 수 없습니다. 닫고 다시 조회하세요.")

    def commit(self,text,callback):
        require(self.reason.get().strip(),"처리 사유를 입력하세요.")
        if messagebox.askyesno("저장 확인",text+"\n저장하시겠습니까?",parent=self) and self.winfo_exists():
            self.page.run(callback)
            self.close()
            self.page.refresh("저장 완료")

    def close(self):
        self.page.dialog=None
        if self.winfo_exists():
            self.destroy()


class JudgmentDialog(Editor):
    def __init__(self,page,item):
        super().__init__(page,item,"일별 근태 판정")
        self.service=AttendanceJudgmentService(page.service.edits.access,now=page.service.edits.now)
        self.picker()
        bar=self.line()
        self.day=self.calendar(bar,"근무일")
        button(bar,"판정 초안 조회",lambda:self.guard(self.load)).pack(side="left")
        self.info=self.text("",BLUE)
        self.detail=tk.Listbox(self.body,height=5,font=self.theme.fonts["body"])
        self.detail.pack(fill="both",expand=True,padx=8)
        bar=self.line()
        self.status=self.choice(bar,"판정",STATES)
        self.counts=self.choice(bar,"출근 인정",COUNTS)
        bar=self.line()
        self.times=[]
        for name in ("인정 지각","인정 조퇴"):
            label(bar,self.theme,name,bg=WHITE).pack(side="left")
            v=tk.StringVar(self,"0:00:00")
            entry(bar,self.theme,textvariable=v,width=11).pack(side="left",padx=8)
            self.times.append(v)
        self.text("인정 시간은 시:분:초로 입력합니다. 결근은 직접 선택해야 하며 일별 확정은 별도입니다.")
        self.day.trace_add("write",lambda *_:self.changed())
        self.changed()
        if item:
            self.guard(self.load)

    def changed(self):
        self.snapshot=None
        self.detail.delete(0,"end")
        self.info.configure(text="직원과 날짜를 선택한 후 판정 초안을 조회하세요.")
        self.reason.delete(0,"end")

    def load(self):
        self.changed()
        emp=self.emp()
        d=self.page.run(lambda:self.service.load(emp,self.day.get()))
        self.snapshot=d
        if d.saved:
            self.detail.insert("end","저장 상태  "+STATES[d.saved["attendance_status"]])
        old=d.saved or {}
        self.info.configure(text=f"초안   {STATES[d.proposal]}     실제 지각 차이 {duration(d.late)}     조퇴 차이 {duration(d.early)}\n"+
                            (" · ".join(d.issues) or "판정 근거를 확인하세요."))
        for p in d.plans:
            self.detail.insert("end","예정  "+plan_text(p))
        for r in d.records:
            self.detail.insert("end","실제  "+stamp(r.check_in_at)+" ~ "+(stamp(r.check_out_at) or "미퇴근"))
        if d.leave:
            self.detail.insert("end","승인  "+LEAVES.get(d.leave.kind,"휴가"))
        if old.get("attendance_status")=="PENDING":
            old={}
        self.status.choose(old.get("attendance_status",d.proposal))
        self.counts.choose(old.get("counts_as_attended",d.leave.counts if d.leave else 1 if d.proposal=="WORKED" else None))
        for v,key,n in zip(self.times,("late_seconds","early_leave_seconds"),(d.late,d.early)):
            v.set(duration(old.get(key,n) or 0))

    def save(self):
        d=self.snapshot
        require(d and d.employee==self.emp() and d.day==self.day.get(),"다시 조회하세요.")
        late,early=map(lambda v:seconds(v.get()),self.times)
        self.commit(f"{self.who.get()} · {d.day} · {self.status.get()} · {self.counts.get()}",
                    lambda:self.service.save(d,self.status.value(),self.counts.value(),late,early,self.reason.get()))


class LeaveDialog(Editor):
    def __init__(self,page,item):
        super().__init__(page,item,"휴가 및 승인 결근 관리")
        self.service=LeaveService(page.service.edits.access)
        self.picker()
        self.listbox=tk.Listbox(self.body,height=5,font=self.theme.fonts["body"],exportselection=False)
        self.listbox.pack(fill="both",expand=True,padx=8)
        self.listbox.bind("<<ListboxSelect>>",lambda e:self.guard(self.select))
        bar=self.line()
        self.title_label=label(bar,self.theme,"신규 등록",fg=BLUE,bg=WHITE)
        self.title_label.pack(side="left")
        button(bar,"신규 등록",self.new,variant="secondary").pack(side="right")
        bar=self.line()
        self.first=self.calendar(bar,"시작일",True)
        self.last=self.calendar(bar,"종료일",True)
        bar=self.line()
        self.kind=self.choice(bar,"종류",LEAVES)
        self.status=self.choice(bar,"승인 상태",APPROVAL,8)
        self.counts=self.choice(bar,"출근 인정",COUNTS,8)
        button(self.line(),"기존 일정 확인",lambda:self.guard(self.preview),variant="secondary").pack(side="left")
        self.plans=tk.Listbox(self.body,height=4,font=self.theme.fonts["body"])
        self.plans.pack(fill="both",expand=True,padx=8)
        for v in (self.first,self.last):
            v.trace_add("write",lambda *_:self.plans.delete(0,"end"))
        self.text("기존 행을 선택하여 수정하거나 승인 상태를 취소로 변경합니다. 원래 일정은 보존됩니다.")
        self.guard(self.changed)

    def new(self):
        self.old=None
        self.listbox.selection_clear(0,"end")
        self.title_label.configure(text="신규 등록")
        self.status.current(0)
        self.counts.current(0)
        self.reason.delete(0,"end")
        self.plans.delete(0,"end")

    def changed(self):
        self.new()
        self.listbox.delete(0,"end")
        self.rows=()
        if self.who.current()<0:
            return
        self.rows=self.page.run(lambda:self.service.list_for(self.emp()))
        for x in self.rows:
            self.listbox.insert("end",f"{x.first} ~ {x.last}     {LEAVES.get(x.kind,x.kind)}    {APPROVAL[x.status]}    {COUNTS[x.counts]}")

    def select(self):
        indices=self.listbox.curselection()
        if not indices:
            return
        x=self.old=self.rows[indices[0]]
        self.first.set(x.first)
        self.last.set(x.last)
        self.kind.choose(x.kind)
        self.status.choose(x.status)
        self.counts.choose(x.counts)
        self.title_label.configure(text="기존 휴가 변경")
        self.reason.delete(0,"end")

    def preview(self):
        self.plans.delete(0,"end")
        rows=self.page.run(lambda:self.service.preview(self.emp(),self.first.get(),self.last.get()))
        for p in rows:
            self.plans.insert("end",plan_text(p))
        if not rows:
            self.plans.insert("end","해당 기간에 유효한 근무 일정이 없습니다.")

    def save(self):
        emp=self.emp()
        period=(self.first.get(),self.last.get())
        if self.old and self.status.value()=="CANCELLED":
            period=(self.old.first,self.old.last)
        self.commit(f"{self.who.get()} · {self.status.get()} · {' ~ '.join(period)}",
                    lambda:self.service.save(emp,*period,self.kind.value(),self.status.value(),
                                             self.counts.value(),self.reason.get(),self.old))


class WorkAllocationDialog(Editor):
    def __init__(self,page,item,snapshot):
        super().__init__(page,item,"근무 실적 배분")
        self.service=WorkAllocationService(page.service.edits.access)
        self.snapshot=snapshot
        r=snapshot.record
        self.text(f"{item.person.title}    {stamp(r.check_in_at)} ~ {stamp(r.check_out_at)}    실제 순근무 "+
                  (duration(r.worked_seconds) if r.worked_seconds is not None else "휴게 확인 필요"),BLUE)
        self.text("일정 변경 감지 · 구간을 재검토하고 배분을 다시 저장하세요." if snapshot.stale else
                  "일정을 선택하고 실제 구간과 휴게시간을 입력하세요. 행을 선택하면 아래에서 수정할 수 있습니다.")
        self.table=ttk.Treeview(self.body,columns=("type","begin","end","rest","net"),
            show="headings",selectmode="browse",height=5)
        for col,name,w in zip(self.table["columns"],("유형","시작","종료","휴게","순근무"),(90,180,180,90,90)):
            self.table.heading(col,text=name)
            self.table.column(col,width=w,minwidth=50)
        scroll=ttk.Scrollbar(self.body,command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.table.pack(fill="both",expand=True,padx=8)
        self.table.bind("<<TreeviewSelect>>",lambda e:self.guard(self.select))
        self.info=self.text("",BLUE)
        self.plans={p.schedule_id:plan_text(p) for p in snapshot.plans}
        self.plan=self.choice(self.line(),"예정 일정",self.plans or {"":"일정 없음"},55)
        bar=self.line()
        self.inputs=[]
        for title,w in (("시작",19),("종료",19),("휴게",9)):
            label(bar,self.theme,title,bg=WHITE).pack(side="left")
            v=tk.StringVar(self)
            self.inputs.append(v)
            entry(bar,self.theme,textvariable=v,width=w).pack(side="left",padx=5)
        bar=self.line()
        for title,act in (("행 추가","add"),("선택 행 적용","edit"),("선택 행 삭제","delete")):
            button(bar,title,lambda k=act:self.guard(lambda:self.modify(k)),variant="secondary").pack(side="left",padx=3)
        if snapshot.saved:
            button(bar,"배분 해제",lambda:self.guard(lambda:self.save(True)),variant="danger").pack(side="right")
        self.text("시작·종료는 날짜와 시각, 휴게는 시:분:초입니다. 입력 후 행 추가 또는 선택 행 적용을 눌러야 표에 반영됩니다.")
        self.parts=list(snapshot.suggest())
        self.render()

    def render(self):
        self.table.delete(*self.table.get_children())
        for i,x in enumerate(self.parts):
            self.table.insert("","end",iid=str(i),values=(KINDS[x.kind],stamp(x.start),stamp(x.end),
                              duration(x.rest),duration(x.net)))
        if self.parts:
            self.table.selection_set("0")
            self.select()
        summary="배분 합계   순근무 "+duration(sum(x.net for x in self.parts))+"    휴게 "+duration(sum(x.rest for x in self.parts))
        try:
            self.snapshot.validate(self.parts)
            summary+="    · 합계 일치"
        except CorrectionError as exc:
            summary+="    · "+str(exc)
        self.info.configure(text=summary)

    def select(self):
        if self.table.selection():
            x=self.parts[int(self.table.selection()[0])]
            if x.schedule in self.plans:
                self.plan.choose(x.schedule)
            for v,t in zip(self.inputs,(stamp(x.start),stamp(x.end),duration(x.rest))):
                v.set(t)

    def modify(self,action):
        idx=self.table.selection()
        require(idx or action=="add","행을 선택하세요.")
        if action=="delete":
            self.parts.pop(int(idx[0]))
        else:
            p=next((p for p in self.snapshot.plans if p.schedule_id==self.plan.value()),None)
            require(p,"연결할 예정 일정이 없습니다.")
            a,b,n=[v.get() for v in self.inputs]
            x=Portion(p.schedule_id,parse(a),parse(b),seconds(n),p.kind)
            require(x.start<x.end and x.net>=0,"구간 및 휴게시간을 확인하세요.")
            if action=="edit":
                self.parts.pop(int(idx[0]))
            self.parts.append(x)
            self.parts.sort(key=lambda z:z.start)
        self.render()

    def save(self,release=False):
        if not release:
            self.snapshot.validate(self.parts)
        self.commit("기존 배분 해제 · 일별 재판정 필요" if release else self.info.cget("text"),
                    lambda:self.service.save(self.snapshot,[] if release else self.parts,self.reason.get(),release=release))
