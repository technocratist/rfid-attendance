"""Card state and incident/replacement forms; all writes go through Service."""
from app.models.rfid_card import mask_uid
from dataclasses import dataclass
import tkinter as tk
from app.gui.components import button, entry, label, panel, combobox
from app.gui.components.table import DataTable, TableColumn
from app.gui.styles import WHITE, BG, MUTED, DANGER, NOTE_INK
from app.models.auth import AuthError
from app.models.rfid_card import (CardIncidentTarget, RfidCard, RfidCardError,
    CardStateError, CardAssignmentError, CARD_STATUS_LABELS, LIVE_CARD_STATUSES, INCIDENT_STATUSES)
from app.services.rfid_card_policy import text

MODES={"state":"카드 상태 변경","incident":"분실·파손·불량 처리","replacement":"대체 카드 지급"}
INCIDENT_OPTIONS={CARD_STATUS_LABELS[s]:s for s in ("LOST","DAMAGED","DEFECTIVE")}
LIMIT=20


@dataclass(frozen=True)
class CardStateCommand:
    mode: str
    target: object
    status: str | None
    reason: str | None
    incident_id: str | None
    replacement: RfidCard | None

    def execute(self,operation):
        card=self.target.card
        expected_id=self.target.assignment.assignment_id if self.target.assignment else None
        if self.mode=="state":
            return operation("set_status",card.card_id,self.status,expected=card,expected_assignment_id=expected_id)
        if self.mode=="incident":
            return operation("report_incident",card.card_id,self.status,expected=card,
                expected_assignment_id=expected_id,reason=self.reason,expected_replacement=self.replacement)
        return operation("replace_incident",card.card_id,expected=card,expected_incident_id=self.incident_id,
            expected_replacement=self.replacement)

    def confirmation(self):
        number=self.target.card.card_number
        if self.mode=="state":
            return f"카드 {number}의 상태를 {CARD_STATUS_LABELS[self.status]}(으)로 변경하시겠습니까?"
        replacement=f"\n대체 카드: {self.replacement.card_number}" if self.replacement else "\n대체 카드 없이 처리합니다."
        if self.mode=="incident":
            return (f"카드 {number}을(를) {CARD_STATUS_LABELS[self.status]} 처리합니다.\n"
                    "기존 할당은 종료되며 해당 물리 카드는 복원할 수 없습니다.\n"
                    "기존 출퇴근 기록은 보존됩니다."+replacement+"\n계속하시겠습니까?")
        return f"기존 카드 {number}의 동일 직원에게{replacement}\n대체 카드 지급을 완료하시겠습니까?"


def make_command(mode,info,*,status=None,reason=None,replacement=None):
    if mode not in MODES or not isinstance(info,CardIncidentTarget):
        raise CardStateError("카드 및 작업을 확인하세요.")
    target=info.target
    if mode=="state":
        if target.card.status not in LIVE_CARD_STATUSES or status not in LIVE_CARD_STATUSES or status==target.card.status:
            raise CardStateError("활성·비활성 상태 전환만 가능합니다.")
        if status=="DISABLED" and target.open_attendance:
            raise CardStateError("미종료 근무를 먼저 처리하세요. 분실 등은 사고 처리 기능을 이용하세요.")
        return CardStateCommand(mode,target,status,None,None,None)
    if mode=="incident":
        if target.card.status not in LIVE_CARD_STATUSES or status not in INCIDENT_STATUSES:
            raise CardStateError("사용 가능·비활성 카드만 사고 처리할 수 있습니다.")
        reason=text(reason,"reason",500)
        if replacement is not None and target.assignment is None:
            raise CardAssignmentError("기존 지급 직원이 없습니다.")
    elif not info.replacement_possible or info.incident is None or replacement is None:
        raise CardAssignmentError("미완료 사고와 대체 카드를 선택하세요.")
    if replacement is not None and (not isinstance(replacement,RfidCard) or replacement.status!="ENABLED"
                                    or replacement.card_id==target.card.card_id):
        raise CardStateError("다른 사용 가능 카드를 선택하세요.")
    return CardStateCommand(mode,target,status,reason,info.incident.incident_id if info.incident else None,replacement)


class CardStateForm(tk.Frame):
    def __init__(self,parent,theme,*,mode,info,operation,save,cancel):
        super().__init__(parent,bg=WHITE,highlightthickness=1,highlightbackground="#DCE3ED")
        self.theme,self.mode,self.info,self.operation=theme,mode,info,operation
        self.saving=False
        self._closed=False
        self._items={}
        self._offset=self._total=0
        self._applied=""
        self.table=None
        self.columnconfigure(0,weight=1)
        target=info.target
        label(self,theme,MODES[mode],font="card",bg=WHITE).grid(row=0,column=0,sticky="ew",padx=16,pady=10)
        details=panel(self,bg=BG)
        details.grid(row=1,column=0,sticky="ew",padx=16,pady=4)
        holder=(f"{target.employee_code or '—'} / {target.employee_name or '—'}" if target.assignment
                else f"{info.employee_code or '—'} / {info.employee_name or '—'}")
        label(details,theme,f"카드 {target.card.card_number} · {CARD_STATUS_LABELS[target.card.status]} · 직원: {holder}",
              font="section",bg=BG,wraplength=650).pack(anchor="w",padx=10,pady=7)
        if target.open_attendance:
            label(details,theme,"미종료 근무가 있습니다. 사고 처리 후에도 원본 근무 기록은 유지됩니다.",
                  bg=BG,fg=NOTE_INK,wraplength=650).pack(anchor="w",padx=10,pady=(0,6))
        self.status=tk.StringVar(self)
        self.reason=tk.StringVar(self)
        self.keyword=tk.StringVar(self)
        if mode=="state":
            self.status.set("DISABLED" if target.card.status=="ENABLED" else "ENABLED")
            label(self,theme,f"변경 상태: {CARD_STATUS_LABELS[self.status.get()]}",
                  bg=WHITE,font="section").grid(row=2,column=0,sticky="ew",padx=16,pady=10)
        elif mode=="incident":
            top=tk.Frame(self,bg=WHITE);top.grid(row=2,column=0,sticky="ew",padx=16,pady=4)
            top.columnconfigure(1,weight=1)
            self.status.set("분실")
            label(top,theme,"사고 유형",bg=WHITE).grid(row=0,column=0,sticky="w",padx=(0,8),pady=4)
            self.status_widget=combobox(top,theme,values=tuple(INCIDENT_OPTIONS),textvariable=self.status)
            self.status_widget.grid(row=0,column=1,sticky="ew",pady=4)
            label(top,theme,"처리 사유 *",bg=WHITE).grid(row=1,column=0,sticky="w",padx=(0,8),pady=4)
            self.reason_field=entry(top,theme,textvariable=self.reason)
            self.reason_field.grid(row=1,column=1,sticky="ew",pady=4)
            label(top,theme,"사고 처리된 물리 카드는 복원할 수 없습니다. 대체 카드는 즉시 또는 추후 지급할 수 있습니다.",
                bg=WHITE,fg=NOTE_INK,wraplength=650).grid(row=2,column=0,columnspan=2,sticky="ew",pady=4)
        elif info.incident:
            label(self,theme,f"사고 처리 상태: {CARD_STATUS_LABELS[info.incident.status]} · 기존 직원에게만 지급",
                  bg=WHITE,fg=NOTE_INK).grid(row=2,column=0,sticky="ew",padx=16,pady=4)
        if mode=="replacement" or (mode=="incident" and target.assignment is not None):
            filters=tk.Frame(self,bg=WHITE);filters.grid(row=3,column=0,sticky="ew",padx=16,pady=4)
            filters.columnconfigure(1,weight=1)
            label(filters,theme,"대체 카드 검색 (UID / 번호)",bg=WHITE).grid(row=0,column=0,padx=(0,8))
            self.search_entry=entry(filters,theme,textvariable=self.keyword,width=18)
            self.search_entry.grid(row=0,column=1,sticky="ew",padx=(0,6))
            self.search_entry.bind("<Return>",lambda _e:self.refresh())
            self.search_button=button(filters,"검색",self.refresh)
            self.search_button.grid(row=0,column=2,padx=4)
            self.clear_button=button(filters,"선택 해제",self.clear_selection,variant="secondary")
            self.clear_button.grid(row=0,column=3,padx=4)
            self.table=DataTable(self,(TableColumn("number","관리 번호",130,90),
                TableColumn("uid","UID",200,120)),height=5)
            self.rowconfigure(4,weight=1)
            self.table.grid(row=4,column=0,sticky="nsew",padx=16)
            self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._sync())
            pager=tk.Frame(self,bg=WHITE);pager.grid(row=5,column=0,sticky="ew",padx=16,pady=3)
            pager.columnconfigure(0,weight=1)
            self.count_label=label(pager,theme,"",font="small",bg=WHITE,fg=MUTED)
            self.count_label.grid(row=0,column=0,sticky="w")
            self.prev=button(pager,"이전",lambda:self.turn(-1),variant="secondary")
            self.next=button(pager,"다음",lambda:self.turn(1),variant="secondary")
            self.prev.grid(row=0,column=1,padx=3);self.next.grid(row=0,column=2)
        self.error=label(self,theme,"",bg=WHITE,fg=DANGER,wraplength=650)
        self.error.grid(row=6,column=0,sticky="ew",padx=16,pady=4)
        actions=tk.Frame(self,bg=WHITE);actions.grid(row=7,column=0,sticky="ew",padx=16,pady=10)
        self.save_button=button(actions,MODES[mode],save,variant="danger" if mode=="incident" else "primary")
        self.save_button.pack(side="right")
        self.cancel_button=button(actions,"취소",cancel,variant="secondary")
        self.cancel_button.pack(side="right",padx=6)
        for widget in (self.save_button,self.cancel_button):
            for key in ("<Return>","<KP_Enter>"):
                widget.bind(key,lambda _e:"break")
        self._trace=self.reason.trace_add("write",lambda *_:self._sync())
        self._sync()

    def start(self):
        if self.table is not None:
            self.refresh()
        if self.mode=="incident" and not self._closed:
            self.reason_field.focus_set()

    def selected(self):
        if self.table is None:
            return None
        selection=self.table.tree.selection()
        return self._items.get(selection[0]) if len(selection)==1 else None

    def clear_selection(self):
        if self.table is not None and not self.saving:
            selection=self.table.tree.selection()
            if selection:
                self.table.tree.selection_remove(*selection)
            self._sync()

    def request(self):
        status=INCIDENT_OPTIONS.get(self.status.get()) if self.mode=="incident" else self.status.get()
        return make_command(self.mode,self.info,status=status,reason=self.reason.get(),replacement=self.selected())

    def _sync(self):
        if self._closed:
            return
        valid=False
        if not self.saving:
            try:
                self.request();valid=True
            except RfidCardError:
                pass
        self.save_button.state(["!disabled" if valid else "disabled"])
        self.cancel_button.state(["disabled" if self.saving else "!disabled"])
        if self.table is not None:
            for widget,enabled in ((self.prev,self._offset>0),(self.next,self._offset+LIMIT<self._total),
                                   (self.search_button,True),(self.clear_button,True)):
                widget.state(["!disabled" if enabled and not self.saving else "disabled"])

    def set_busy(self,busy):
        self.saving=busy
        self._sync()

    def refresh(self):
        return self._load(self.keyword.get(),0)

    def turn(self,direction):
        offset=self._offset+direction*LIMIT
        if direction in (-1,1) and 0<=offset<self._total:
            return self._load(self._applied,offset)
        return False

    def _load(self,keyword,offset):
        if self._closed or self.saving or self.table is None:
            return False
        self._items={}
        self.table.set_rows(())
        self._offset=self._total=0
        try:
            result=self.operation("search",keyword=keyword,status="ENABLED",assigned=False,limit=LIMIT,offset=offset)
        except AuthError:
            return False
        except RfidCardError as exc:
            self.error.configure(text=str(exc));self._sync();return False
        except Exception:
            self.error.configure(text="대체 카드 조회 실패");self._sync();return False
        if self._closed:
            return False
        self._items={x.card.card_id:x.card for x in result.items if x.card.card_id!=self.info.target.card.card_id}
        self.table.set_rows((c.card_id,(c.card_number,mask_uid(c.uid))) for c in self._items.values())
        self._offset,self._total,self._applied=result.offset,result.total,keyword
        self.count_label.configure(text=f"검색 결과 {result.total}장 · {result.offset//LIMIT+1} 페이지")
        self.error.configure(text="")
        self._sync()
        return True

    def destroy(self):
        self._closed=True
        self.reason.trace_remove("write",self._trace)
        self.reason.set("")
        self.keyword.set("")
        self._items.clear()
        super().destroy()
