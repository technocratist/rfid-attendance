"""STEP 22-C. Substitution history and lifecycle for the schedule workspace."""
import tkinter as tk
from app.gui.components import panel, button, entry, label, combobox
from app.gui.components.date_picker import DatePicker, MAX_DATE
from app.gui.components.table import DataTable, TableColumn
from app.gui.components.schedule_editor import interval
from app.gui.components.substitution_dialog import SubstitutionDialog, identity, ACTIONS
from app.gui.schedule_calendar_policy import duration
from app.gui.styles import BG, WHITE, MUTED, BLUE, DANGER, SUCCESS
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.employee import WORKPLACES
from app.models.work_schedule import WorkScheduleError, WorkScheduleConflict
from app.services.substitution_policy import REASONS

COLUMNS = (("day","대타 시작일",110),("state","상태",80),("original","원래 근무자 · 사번",165),
           ("sub","대타근무자 · 사번",165),("site","실제 근무지",190),("time","근무 구간",165),
           ("pause","휴게",85),("net","순근무",85),("reason","사유 분류",110))


def project(rows, people, keyword):
    index = {p.employee_id:p for p in people}
    key = keyword.strip().casefold()
    for row in sorted(rows,key=lambda r:(r.start_at,r.created_at),reverse=True):
        owner = index.get(row.original_employee_id)
        sub = index.get(row.employee_id)
        if key and not any(key in v.casefold() for person in (owner,sub) if person
                           for v in (person.name,person.employee_code)):
            continue
        yield row,(row.work_date,"예정" if row.status=="ACTIVE" else "취소",
                   identity(owner),identity(sub),WORKPLACES.get(row.workplace_code,"미지정"),
                   interval(row.work_date,row.start_at,row.end_at),duration(row.planned_break_seconds),
                   duration(row.end_at-row.start_at-row.planned_break_seconds),
                   REASONS.get(row.reason_code,"기존 기록"))


class SubstitutionListView(tk.Frame):
    def __init__(self,parent,theme,operation):
        super().__init__(parent,bg=BG)
        self.theme,self.operation = theme,operation
        self.visible = False
        self.dialog = None
        self.rows = {}
        self.start,self.end,self.keyword = [tk.StringVar(self) for _ in range(3)]
        self.columnconfigure(0,weight=1)
        self.rowconfigure(3,weight=1)
        box = panel(self)
        box.grid(row=0,column=0,sticky="ew")
        def line():
            frame=tk.Frame(box,bg=WHITE)
            frame.pack(fill="x",padx=10,pady=5)
            return frame
        dates = line()
        label(dates,theme,"대타 시작일",bg=WHITE).pack(side="left",padx=(0,8))
        self.first = DatePicker(dates,theme,self.start,max_date=lambda:MAX_DATE,title="조회 시작일")
        self.last = DatePicker(dates,theme,self.end,max_date=lambda:MAX_DATE,title="조회 종료일")
        self.first.pack(side="left")
        label(dates,theme,"~",bg=WHITE).pack(side="left",padx=5)
        self.last.pack(side="left")
        self.state_box = combobox(dates,theme,values=("전체 상태","예정","취소"),width=10)
        self.state_box.current(0)
        self.state_box.pack(side="left",padx=10)
        search = line()
        label(search,theme,"이름·사번",bg=WHITE).pack(side="left",padx=(0,12))
        self.field = entry(search,theme,textvariable=self.keyword,width=18)
        self.field.pack(side="left",expand=True,fill="x")
        self.field.bind("<Return>",lambda _:self.refresh())
        button(search,"조회",self.refresh,width=8).pack(side="left",padx=5)
        button(search,"초기화",self.reset,variant="secondary",width=8).pack(side="left")
        self.status = label(self,theme,"",fg=MUTED,font="small")
        self.status.grid(row=1,column=0,sticky="ew",pady=7)
        actions = tk.Frame(self,bg=BG)
        actions.grid(row=2,column=0,sticky="ew",pady=(0,6))
        self.buttons = {}
        for action,title in ACTIONS.items():
            variant = {"register":"primary","cancel":"danger"}.get(action,"secondary")
            b = button(actions,title,lambda a=action:self.open_dialog(a),variant=variant,width=11)
            b.pack(side="left",padx=(0,5))
            self.buttons[action] = b
        self.table = DataTable(self,[TableColumn(k,t,w,65,stretch=False) for k,t,w in COLUMNS])
        self.table.grid(row=3,column=0,sticky="nsew")
        self.table.tree.tag_configure("cancelled",foreground=MUTED,background="#F3F5F8")
        self.table.tree.bind("<<TreeviewSelect>>",self.selection)
        self.table.tree.bind("<Double-1>",self.double_click)
        self.guide=label(self,theme,"기간 공란은 전체 조회 · 원래 근무자와 대타근무자 모두 검색 · 수정·교체 전 일정은 취소 이력으로 보존",
              font="small",fg=MUTED)
        self.guide.grid(row=4,column=0,sticky="w",pady=5)
        for var in (self.start,self.end,self.keyword):
            var.trace_add("write",self.invalidate)
        self.state_box.bind("<<ComboboxSelected>>",lambda _:self.refresh())
        self.ready = False
        self.selection()

    def reset(self):
        for var in (self.start,self.end,self.keyword):
            var.set("")
        self.state_box.current(0)
        self.refresh()

    def selected(self):
        return self.rows.get(next(iter(self.table.selected_ids()),None))

    def selection(self,*_):
        current = self.selected()
        for action,b in self.buttons.items():
            enabled = self.__dict__.get("replacement_id") is None and self.ready and (action=="register" or (current and current.status=="ACTIVE"))
            b.state(["!disabled" if enabled else "disabled"])

    def invalidate(self,*_):
        self.ready = False
        self.rows = {}
        self.table.set_rows(())
        self.selection()
        self.status.configure(text="조건을 변경했습니다. 조회를 눌러 주세요." if self.visible else "",fg=MUTED)

    def refresh(self,message=""):
        if not self.visible:
            return False
        self.invalidate()
        try:
            people = self.operation("people")
            rows = self.operation("search",start_date=self.start.get() or None,end_date=self.end.get() or None,
                                  status=(None,"ACTIVE","CANCELLED")[self.state_box.current()])
            if self.__dict__.get("replacement_id") is not None:
                rows = [r for r in rows if r.employee_id==self.replacement_id]
            result = tuple(project(rows,people,self.keyword.get()))
        except AuthError:
            self.on_hide()
            return False
        except WorkScheduleError as exc:
            self.status.configure(text=message+str(exc),fg=DANGER)
            return False
        except Exception:
            self.status.configure(text=message+"목록 조회 실패 · DB와 연결 상태를 확인하세요.",fg=DANGER)
            return False
        self.rows = {r.substitution_id:r for r,_ in result}
        self.table.set_rows((r.substitution_id,values) for r,values in result)
        for r,_ in result:
            if r.status=="CANCELLED":
                self.table.tree.item(r.substitution_id,tags=("cancelled",))
        count = sum(r.status=="ACTIVE" for r,_ in result)
        self.status.configure(text=message+f"조회 {len(result)}건   ·   예정 {count}건   ·   취소 {len(result)-count}건",
                              fg=SUCCESS if message else BLUE)
        self.ready = True
        self.selection()
        return True

    def double_click(self,event):
        tree = self.table.tree
        ident = tree.identify_row(event.y)
        if ident in self.rows and self.rows[ident].status=="ACTIVE":
            tree.selection_set(ident)
            self.open_dialog("modify")

    def open_dialog(self,action):
        if self.__dict__.get("replacement_id") is not None:return False
        if not self.visible or not self.ready or self.dialog is not None or action not in ACTIONS:
            return False
        row = None if action=="register" else self.selected()
        snap = None
        try:
            if action!="register":
                if not row or row.status!="ACTIVE":
                    return False
                snap = self.operation("load",row.original_schedule_id)
                if row not in snap.active:
                    raise WorkScheduleConflict("배정이 변경되었습니다. 다시 조회하세요.")
            people = self.operation("people")
            day = self.start.get() or today_kst().isoformat()
            self.dialog = SubstitutionDialog(self,self.theme,self.operation,people,day,action,row,snap)
            saved = self.dialog.show()
        except AuthError:
            self.on_hide()
            return False
        except WorkScheduleError as exc:
            self.status.configure(text=str(exc),fg=DANGER)
            return False
        except Exception:
            self.status.configure(text="대타 화면을 열지 못했습니다. 다시 조회하세요.",fg=DANGER)
            return False
        finally:
            self.dialog = None
        if saved and self.visible:
            self.refresh(ACTIONS[action]+" 완료   ·   ")
        return bool(saved)

    def on_show(self):
        self.visible = True
        self.refresh()

    def on_hide(self):
        self.visible = False
        if self.dialog is not None:
            self.dialog.cancel()
        self.first.close()
        self.last.close()
        self.invalidate()
