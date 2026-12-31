"""STEP 20.6–20.7: branch-scoped card handoff UI; Service owns all writes."""
from app.models.rfid_card import mask_uid
from dataclasses import dataclass
import tkinter as tk

from app.gui.components import button, entry, label, panel
from app.gui.components.table import DataTable, TableColumn
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS, NOTE_INK
from app.infrastructure.system_clock import local_datetime
from app.models.auth import AuthError
from app.models.employee import WORKPLACES
from app.models.rfid_card import (AssignmentTarget, AssignmentEmployee, RfidCardError,
                                  CardAssignmentError, CardStateError, CARD_STATUS_LABELS)
from app.services.rfid_card_policy import candidate_block_reason, text

MODES = {"assign":"카드 할당", "revoke":"카드 회수", "reassign":"카드 재할당"}
CARD_STATUS = CARD_STATUS_LABELS
EMPLOYEE_STATUS = {"ACTIVE":"재직","INACTIVE":"비활성","RESIGNED":"퇴직"}
PAGE_LIMIT = 50
EMPLOYEE_COLUMNS = (
    TableColumn("code","사번",85,70,stretch=False),
    TableColumn("name","직원명",125,95),
    TableColumn("workplace","소속 지점",170,110),
    TableColumn("status","직원 상태",90,70,stretch=False),
    TableColumn("current_card","현재 지급 카드",125,105),
    TableColumn("available","할당 가능 여부",165,115),
)


def _time(value):
    try:
        return local_datetime(value).strftime("%Y-%m-%d %H:%M:%S KST")
    except (ValueError, OverflowError, OSError, TypeError):
        return "시각 확인 필요"


def check_action(mode, target):
    """Preview gate only: Service revalidates the live card and assignment."""
    if mode not in MODES or not isinstance(target,AssignmentTarget):
        raise CardAssignmentError("카드 및 작업을 선택하세요.")
    current = target.assignment
    if mode == "assign" and current is not None:
        raise CardAssignmentError("이미 직원에게 할당된 카드입니다.")
    if mode != "assign" and current is None:
        raise CardAssignmentError("회수할 카드 할당 관계가 없습니다.")
    if mode != "revoke" and target.card.status!="ENABLED":
        raise CardStateError("사용 가능한 카드만 할당할 수 있습니다.")
    if mode != "assign" and target.open_attendance:
        raise CardAssignmentError("미종료 근무 기록을 먼저 처리하세요.")


def employee_row(item, today):
    card = "—"
    if item.current_card_id is not None:
        status=CARD_STATUS.get(item.current_card_status,item.current_card_status or "확인 필요")
        card=f"{item.current_card_number or '번호 확인 필요'} ({status})"
    blocked=candidate_block_reason(item,today)
    return (item.employee_code,item.name,WORKPLACES.get(item.workplace_code,item.workplace_code or "—"),
            EMPLOYEE_STATUS.get(item.status,item.status),card,
            "할당 가능" if blocked is None else (
                "이미 지급됨" if item.current_card_id is not None else
                "근무 미종료" if item.open_attendance else "재직 조건 불충족"))


@dataclass(frozen=True)
class AssignmentCommand:
    """Immutable confirmed intent, using stable IDs and the read snapshots."""
    mode: str
    target: AssignmentTarget
    employee: AssignmentEmployee | None
    reason: str | None

    def execute(self, operation):
        card=self.target.card
        if self.mode=="assign":
            return operation("assign",card.card_id,self.employee.employee_id,
                expected_card=card,expected_employee_revision=self.employee.revision)
        kwargs=dict(expected_card=card,
                    expected_assignment_id=self.target.assignment.assignment_id,reason=self.reason)
        if self.mode=="revoke":
            return operation("revoke",card.card_id,**kwargs)
        return operation("reassign",card.card_id,self.employee.employee_id,
            expected_employee_revision=self.employee.revision,**kwargs)

    def confirmation(self):
        card=f"카드 {self.target.card.card_number}"
        holder=f"{self.target.employee_code or '—'} / {self.target.employee_name or '직원 정보 없음'}"
        if self.mode=="assign":
            return f"{card} → {self.employee.employee_code} / {self.employee.name}\n\n신규 할당하시겠습니까?"
        if self.mode=="revoke":
            return f"{card} · {holder}\n\n현재 할당을 종료하시겠습니까? 기존 출퇴근 기록은 보존됩니다."
        return (f"{card}\n기존 직원: {holder}\n"
                f"새 직원: {self.employee.employee_code} / {self.employee.name}\n\n"
                "기존 할당을 종료하고 새 직원에게 재할당하시겠습니까? 기존 출퇴근 기록은 보존됩니다.")


def make_command(mode, target, employee=None, *, today=None, reason=None):
    check_action(mode,target)
    if mode in ("assign","reassign"):
        if not isinstance(employee,AssignmentEmployee) or not isinstance(today,str):
            raise CardAssignmentError("할당할 직원을 선택하세요.")
        if target.assignment is not None and employee.employee_id==target.assignment.employee_id:
            raise CardAssignmentError("현재 직원과 다른 직원을 선택하세요.")
        blocked=candidate_block_reason(employee,today)
        if blocked is not None:
            raise CardAssignmentError(blocked)
    else:
        employee=None
    # Initial assignment has the fixed audit event RFID_CARD_ASSIGNED.
    # Existing schema stores change reason on the closed assignment only.
    reason=None if mode=="assign" else text(reason,"reason",500)
    return AssignmentCommand(mode,target,employee,reason)


class CardAssignmentForm(tk.Frame):
    """Inline view with paginated employee lookup and explicit confirmation."""
    def __init__(self,parent,theme,*,mode,target,operation,save,cancel):
        super().__init__(parent,bg=WHITE,highlightthickness=1,highlightbackground="#DCE3ED")
        self.mode,self.target,self.operation=mode,target,operation
        self.saving=False
        self._closed=False
        self._items={}
        self._today=None
        self._offset=self._total=0
        self._applied_keyword=""
        self.table=None
        self.columnconfigure(0,weight=1)
        label(self,theme,MODES[mode],font="card",bg=WHITE).grid(
            row=0,column=0,sticky="ew",padx=16,pady=(12,5))
        info=panel(self,bg=BG)
        info.grid(row=1,column=0,sticky="ew",padx=16,pady=(0,8))
        info.columnconfigure(0,weight=1)
        card=target.card
        label(info,theme,f"관리 번호: {card.card_number}  ·  카드 상태: {CARD_STATUS.get(card.status,card.status)}",
              font="section",bg=BG,wraplength=600).grid(row=0,column=0,sticky="ew",padx=10,pady=(8,3))
        label(info,theme,f"UID: {mask_uid(card.uid)}",font="small",bg=BG,wraplength=600).grid(
            row=1,column=0,sticky="ew",padx=10,pady=(0,3))
        if target.assignment is None:
            holder="현재 지급 직원: 미할당"
            label(info,theme,holder,fg=MUTED,bg=BG).grid(row=2,column=0,sticky="ew",padx=10,pady=(0,8))
        else:
            holder=f"현재 지급 직원: {target.employee_code or '—'} / {target.employee_name or '직원 정보 없음'}"
            label(info,theme,holder,bg=BG,wraplength=600).grid(row=2,column=0,sticky="ew",padx=10,pady=(0,3))
            details=f"할당 시작: {_time(target.assignment.assigned_at)}  ·  처리 관리자: {target.assigned_by_label or '—'}"
            label(info,theme,details,font="small",fg=MUTED,bg=BG,wraplength=600).grid(
                row=3,column=0,sticky="ew",padx=10,pady=(0,8))

        self.keyword=tk.StringVar(self)
        self.selection_note=None
        if mode!="revoke":
            filters=tk.Frame(self,bg=WHITE)
            filters.grid(row=2,column=0,sticky="ew",padx=16,pady=(0,5))
            filters.columnconfigure(1,weight=1)
            label(filters,theme,"직원 검색 (이름 / 사번)",font="small",bg=WHITE).grid(
                row=0,column=0,sticky="w",padx=(0,6))
            self.search_entry=entry(filters,theme,textvariable=self.keyword,width=15)
            self.search_entry.grid(row=0,column=1,sticky="ew",padx=(0,6))
            self.search_entry.bind("<Return>",lambda _e:self.refresh())
            self.search_button=button(filters,"검색",self.refresh)
            self.search_button.grid(row=0,column=2,padx=(0,4))
            self.reset_button=button(filters,"초기화",self.reset,variant="secondary")
            self.reset_button.grid(row=0,column=3)
            self.rowconfigure(3,weight=1)
            self.table=DataTable(self,EMPLOYEE_COLUMNS,height=6)
            self.table.grid(row=3,column=0,sticky="nsew",padx=16)
            self.table.tree.tag_configure("unavailable",foreground=MUTED)
            self.table.tree.tag_configure("available",foreground=SUCCESS)
            self.table.tree.bind("<<TreeviewSelect>>",self._selection_changed)
            pages=tk.Frame(self,bg=WHITE)
            pages.grid(row=4,column=0,sticky="ew",padx=16,pady=3)
            pages.columnconfigure(0,weight=1)
            self.count_label=label(pages,theme,"",font="small",fg=MUTED,bg=WHITE)
            self.count_label.grid(row=0,column=0,sticky="w")
            self.prev_button=button(pages,"이전",lambda:self.turn_page(-1),variant="secondary")
            self.next_button=button(pages,"다음",lambda:self.turn_page(1),variant="secondary")
            self.prev_button.grid(row=0,column=1,padx=3)
            self.next_button.grid(row=0,column=2)
            self.selection_note=label(self,theme,"",font="small",bg=WHITE,wraplength=600)
            self.selection_note.grid(row=5,column=0,sticky="ew",padx=16,pady=(0,3))

        self.reason=tk.StringVar(self)
        if mode!="assign":
            reasons=tk.Frame(self,bg=WHITE)
            reasons.grid(row=6,column=0,sticky="ew",padx=16,pady=(3,3))
            reasons.columnconfigure(1,weight=1)
            label(reasons,theme,"변경 사유 *",bg=WHITE).grid(row=0,column=0,sticky="w",padx=(0,8))
            self.reason_field=entry(reasons,theme,textvariable=self.reason,width=25)
            self.reason_field.grid(row=0,column=1,sticky="ew")
            label(reasons,theme,"예: 퇴직, 인사이동, 카드 반납 (최대 500자)",font="small",fg=MUTED,bg=WHITE).grid(
                row=1,column=1,sticky="w",pady=2)
        else:
            label(self,theme,"신규 지급 · 관리자는 현재 로그인 계정으로 기록됩니다.",font="small",fg=MUTED,bg=WHITE).grid(
                row=6,column=0,sticky="w",padx=16,pady=4)

        self.error=label(self,theme,"",font="small",fg=DANGER,bg=WHITE,wraplength=600)
        self.error.grid(row=7,column=0,sticky="ew",padx=16,pady=3)
        actions=tk.Frame(self,bg=WHITE)
        actions.grid(row=8,column=0,sticky="ew",padx=16,pady=(4,12))
        self.save_button=button(actions,MODES[mode],save,variant="danger" if mode=="revoke" else "primary")
        self.save_button.pack(side="right")
        self.cancel_button=button(actions,"취소",cancel,variant="secondary")
        self.cancel_button.pack(side="right",padx=8)
        for widget in (self.save_button,self.cancel_button):
            for key in ("<Return>","<KP_Enter>"):
                widget.bind(key,lambda _e:"break")
        self._reason_trace=self.reason.trace_add("write",lambda *_:self._sync_buttons())
        self._selection_changed()

    def start(self):
        if self.table is not None:
            self.refresh()
            if not self._closed:
                self.search_entry.focus_set()
        else:
            self.reason_field.focus_set()

    def selected(self):
        if self.table is None:
            return None
        selection=self.table.tree.selection()
        return self._items.get(selection[0]) if len(selection)==1 else None

    def _selected_blocked(self,item):
        if item is None:
            return "직원을 선택하세요."
        if self.target.assignment is not None and item.employee_id==self.target.assignment.employee_id:
            return "현재 직원과 다른 직원을 선택하세요."
        return candidate_block_reason(item,self._today)

    def _selection_changed(self,_event=None):
        if self._closed:
            return
        if self.selection_note is not None:
            item=self.selected()
            blocked=self._selected_blocked(item)
            note=blocked or f"선택: {item.employee_code} / {item.name} · 할당 가능"
            self.selection_note.configure(text=note,fg=NOTE_INK if blocked else SUCCESS)
        self._sync_buttons()

    def _sync_buttons(self):
        if self._closed:
            return
        enabled=not self.saving and (self.mode=="revoke" or self._selected_blocked(self.selected()) is None)
        if self.mode!="assign":
            enabled=enabled and bool(self.reason.get().strip())
        self.save_button.state(["!disabled" if enabled else "disabled"])
        if self.table is not None:
            for widget,okay in ((self.search_button,not self.saving),(self.reset_button,not self.saving),
                    (self.prev_button,not self.saving and self._offset>0),
                    (self.next_button,not self.saving and self._offset+PAGE_LIMIT<self._total)):
                widget.state(["!disabled" if okay else "disabled"])

    def set_busy(self,busy):
        self.saving=bool(busy)
        self._sync_buttons()

    def _load(self,keyword,offset):
        if self._closed or self.saving or self.table is None:
            return False
        self._items={}
        self._today=None
        self._offset=self._total=0
        self.table.set_rows(())
        self.count_label.configure(text="")
        self.error.configure(text="")
        try:
            page=self.operation("assignment_employees",keyword=keyword,limit=PAGE_LIMIT,offset=offset)
            if offset and not page.items:
                page=self.operation("assignment_employees",keyword=keyword,limit=PAGE_LIMIT,offset=0)
        except AuthError:
            self.error.configure(text="관리자 세션을 확인할 수 없습니다.")
            self._selection_changed()
            return False
        except RfidCardError as exc:
            self.error.configure(text=str(exc))
            self._selection_changed()
            return False
        except Exception:
            self.error.configure(text="직원 명부를 조회할 수 없습니다.")
            self._selection_changed()
            return False
        self._items={item.employee_id:item for item in page.items}
        self._today=page.today
        self._offset,self._total=page.offset,page.total
        self._applied_keyword=keyword
        self.table.set_rows((item.employee_id,employee_row(item,page.today)) for item in page.items)
        for item in page.items:
            self.table.tree.item(item.employee_id,tags=("unavailable" if self._selected_blocked(item) else "available",))
        self.count_label.configure(text=f"{page.total}명 · {page.offset//PAGE_LIMIT+1} / {max(1,(page.total+PAGE_LIMIT-1)//PAGE_LIMIT)} 페이지")
        self._selection_changed()
        return True

    def refresh(self):
        return self._load(self.keyword.get(),0)

    def reset(self):
        self.keyword.set("")
        return self.refresh()

    def turn_page(self,direction):
        offset=self._offset+direction*PAGE_LIMIT
        if direction not in (-1,1) or not 0<=offset<self._total:
            return False
        return self._load(self._applied_keyword,offset)

    def request(self):
        return make_command(self.mode,self.target,self.selected(),today=self._today,reason=self.reason.get())

    def destroy(self):
        self._closed=True
        self.reason.trace_remove("write",self._reason_trace)
        self.reason.set("")
        self.keyword.set("")
        self._items.clear()
        super().destroy()
