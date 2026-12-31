"""STEP 20.11–13: shared card history and employee card-selection dialogs.

Dialogs do not own DB transactions. Authorization is checked at every load and
mutation. All modal children are owned by their page so navigation/logout can
destroy them and cancel any pending selection.
"""
import tkinter as tk

from app.gui.components import button, label, entry
from app.gui.components.date_picker import DatePicker
from app.gui.components.dialogs import ModalDialog, confirm_save, ask_text, _exists
from app.gui.components.table import DataTable, TableColumn
from app.gui.styles import BG, WHITE, MUTED, DANGER, SUCCESS
from app.infrastructure.system_clock import local_datetime
from app.models.auth import AuthError
from app.models.rfid_card import CARD_STATUS_LABELS, RfidCardError, mask_uid
from scripts.windows_autostart import AlreadyRunning

LIMIT=50
EVENT_LABELS={"RFID_CARD_ASSIGNED":"신규 할당","RFID_CARD_REASSIGNED":"재할당",
              "RFID_CARD_REPLACEMENT_ASSIGNED":"대체 카드 지급"}


def stamp(value):
    if value is None:
        return "—"
    try:
        return local_datetime(value).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError,OverflowError,OSError):
        return "시각 확인 필요"


def card_label(card):
    return f"{card.card_number} · {mask_uid(card.uid)} · {CARD_STATUS_LABELS.get(card.status,'확인 필요')}"


def history_values(item):
    a=item.assignment
    return (item.card.card_number,item.card.masked_uid,item.employee_code,item.employee_name,
            stamp(a.assigned_at),stamp(a.returned_at),"할당 중" if a.returned_at is None else "회수 완료",
            item.assigned_by_label,item.returned_by_label,EVENT_LABELS.get(item.assignment_event,"이력 없음 / 이전 등록"),
            a.return_reason or "—")


def _columns(spec):
    return tuple(TableColumn(k,title,width,80,stretch=False) for k,title,width in spec)


HISTORY_COLUMNS=_columns((
    ("number","관리 번호 (현재)",130),("uid","UID (마스킹)",135),("code","사번",100),
    ("name","직원 이름 (현재)",160),("assigned","할당 시각 (KST)",170),
    ("returned","회수 시각 (KST)",170),("state","할당 상태",100),
    ("assigner","할당 관리자",175),("returner","회수 관리자",175),
    ("event","할당 구분",145),("reason","회수 사유",280),
))
CHOICE_COLUMNS=_columns((("number","관리 번호",140),("uid","UID (마스킹)",135),("status","상태",100)))


class CardChoiceDialog(ModalDialog):
    """Choose one available card; this never writes to SQLite."""
    def __init__(self,parent,theme,*,operation,authorize):
        super().__init__(parent,theme,title="미할당 카드 선택")
        self.operation,self.authorize=operation,authorize
        self._items={}
        self.offset=self.total=0
        self._query=""
        self.keyword=tk.StringVar(self)
        controls=tk.Frame(self.body,bg=WHITE)
        controls.grid(row=0,column=0,sticky="ew",padx=10,pady=10)
        label(controls,theme,"관리 번호 / UID",bg=WHITE).pack(side="left")
        field=entry(controls,theme,textvariable=self.keyword,width=18)
        field.pack(side="left",fill="x",expand=True,padx=8)
        field.bind("<Return>",lambda _e:self.refresh())
        button(controls,"검색",self.refresh).pack(side="right")
        self._default_focus=field
        self.table=DataTable(self.body,CHOICE_COLUMNS,height=8)
        self.table.configure(width=min(560,self.winfo_screenwidth()-100),height=250)
        self.table.grid_propagate(False)
        self.table.grid(row=1,column=0,sticky="ew",padx=10)
        self.message=label(self.body,theme,"",bg=WHITE,font="small",wraplength=440)
        self.message.grid(row=2,column=0,sticky="ew",padx=10,pady=4)
        actions=tk.Frame(self.body,bg=WHITE)
        actions.grid(row=3,column=0,sticky="ew",padx=10,pady=10)
        self.prev=button(actions,"이전",lambda:self.load(self._query,self.offset-LIMIT),variant="secondary")
        self.prev.pack(side="left")
        self.next=button(actions,"다음",lambda:self.load(self._query,self.offset+LIMIT),variant="secondary")
        self.next.pack(side="left",padx=5)
        button(actions,"취소",self.cancel,variant="secondary").pack(side="right")
        self.choose=button(actions,"선택",self.select)
        self.choose.pack(side="right",padx=5)
        self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._buttons(),add="+")
        self.refresh()

    def _buttons(self):
        self.prev.state(["!disabled" if self.offset>0 else "disabled"])
        self.next.state(["!disabled" if self.offset+LIMIT<self.total else "disabled"])
        self.choose.state(["!disabled" if self.table.selected_ids() and self.table.selected_ids()[0] in self._items else "disabled"])

    def load(self,keyword,offset):
        if offset<0:
            return False
        self._items={}
        self.table.set_rows(())
        self.offset=self.total=0
        try:
            self.authorize()
            result=self.operation("search",keyword=keyword,status="ENABLED",assigned=False,limit=LIMIT,offset=offset)
            self._query,self.offset,self.total=keyword,result.offset,result.total
            self._items={x.card.card_id:x.card for x in result.items if x.assignment is None and x.card.status=="ENABLED"}
            self.table.set_rows((c.card_id,(c.card_number,mask_uid(c.uid),CARD_STATUS_LABELS[c.status])) for c in self._items.values())
            self.message.configure(text=f"미할당 카드 {result.total}장 · {self.offset//LIMIT+1}/{max(1,(self.total+LIMIT-1)//LIMIT)} 페이지",fg=MUTED)
        except AuthError:
            self.cancel()
            return False
        except RfidCardError as exc:
            self.message.configure(text=str(exc),fg=DANGER)
        except Exception:
            self.message.configure(text="카드 조회 실패. DB 상태를 확인하세요.",fg=DANGER)
        self._buttons()
        return True

    def refresh(self):
        return self.load(self.keyword.get(),0)

    def select(self):
        ids=self.table.selected_ids()
        if len(ids)!=1 or ids[0] not in self._items:
            return
        try:
            self.authorize()
        except AuthError:
            self.cancel()
            return
        self._finish(self._items[ids[0]])

    def destroy(self):
        self._items={}
        self.keyword.set("")
        super().destroy()


class NewCardDraftDialog(ModalDialog):
    """Re-use the dedicated HID form: capture only, no DB writes."""
    def __init__(self,parent,theme,*,branch,authorize):
        super().__init__(parent,theme,title="신규 카드 정보 입력")
        from app.gui.pages.cards import CardRegistrationForm
        self.authorize=authorize
        self.form=CardRegistrationForm(self.body,theme,branch=branch,save=self.select,cancel=self.cancel)
        self.form.grid(row=0,column=0,sticky="ew")
        self.form.status_field.state(["disabled"])
        self.form.save_button.configure(text="선택 (아직 저장하지 않음)")
        self.form.capture.reset()
        self._default_focus=self.form.uid_field

    def select(self):
        try:
            self.authorize()
            data=self.form.data()
        except AuthError:
            self.cancel()
            return
        except RfidCardError as exc:
            self.form.error.configure(text=str(exc))
            return
        self._finish(data)


class HistoryDatePicker(DatePicker):
    """Restore the history modal's local grab after the shared calendar closes."""
    def _popup_closed(self,popup):
        super()._popup_closed(popup)
        modal=self.winfo_toplevel()
        if (_exists(modal) and modal.winfo_viewable() and not getattr(modal,"_closing_history",False)
                and modal.grab_current() is None):
            modal.grab_set()


class CardHistoryDialog(ModalDialog):
    def __init__(self,parent,theme,*,operation,authorize,card_id=None,employee=None,
                 branch=None,lock_factory=None):
        super().__init__(parent,theme,title="RFID 카드 할당 이력")
        self.operation,self.authorize=operation,authorize
        self.card_id,self.employee=card_id,employee
        self.branch,self.lock_factory=branch,lock_factory
        self.target=None
        self._rows={}
        self.offset=self.total=0
        self._period=("","")
        self.mutating=False
        self.changed=False
        self.start,self.end=tk.StringVar(self),tk.StringVar(self)
        self.pickers=[]
        self._closing_history=False
        heading="직원별 카드 관리 · "+employee.name+" ("+employee.employee_code+")" if employee else "카드별 할당 이력"
        label(self.body,theme,heading,font="section",bg=WHITE).grid(row=0,column=0,sticky="ew",padx=12,pady=(10,4))
        self.current=label(self.body,theme,"",bg=WHITE,fg=MUTED,wraplength=700)
        self.current.grid(row=1,column=0,sticky="ew",padx=12,pady=4)
        actions=tk.Frame(self.body,bg=WHITE)
        actions.grid(row=2,column=0,sticky="ew",padx=12,pady=4)
        self.assign_button=self.new_button=self.revoke_button=None
        if employee is not None:
            self.assign_button=button(actions,"미할당 카드 선택",lambda:self.assign(False),variant="secondary")
            self.assign_button.pack(side="left")
            self.new_button=button(actions,"신규 카드 등록·할당",lambda:self.assign(True),variant="secondary")
            self.new_button.pack(side="left",padx=5)
            self.revoke_button=button(actions,"현재 카드 회수",self.revoke,variant="secondary")
            self.revoke_button.pack(side="left")
            for widget in (self.assign_button,self.new_button,self.revoke_button):
                widget.bind("<Return>",lambda _e:"break")
                widget.bind("<KP_Enter>",lambda _e:"break")
        controls=tk.Frame(self.body,bg=WHITE)
        controls.grid(row=3,column=0,sticky="ew",padx=12,pady=5)
        label(controls,theme,"사용 기간",bg=WHITE).pack(side="left",padx=(0,6))
        for title,var in (("시작일",self.start),("종료일",self.end)):
            picker=HistoryDatePicker(controls,theme,var,title=title,before_open=self._before_calendar)
            picker.pack(side="left",fill="x",expand=True,padx=3)
            self.pickers.append(picker)
        button(controls,"조회",self.refresh).pack(side="left",padx=4)
        button(controls,"초기화",self.reset,variant="secondary").pack(side="left")
        self.table=DataTable(self.body,HISTORY_COLUMNS,height=8)
        self.table.configure(width=max(300,min(1100,self.winfo_screenwidth()-120)),height=240)
        self.table.grid_propagate(False)
        self.table.grid(row=4,column=0,sticky="ew",padx=12,pady=4)
        self.table.tree.bind("<<TreeviewSelect>>",self._detail,add="+")
        self.detail=tk.Text(self.body,height=4,width=1,wrap="word",bg=WHITE,
                            font=theme.fonts["body"],relief="flat",state="disabled")
        self.detail.grid(row=5,column=0,sticky="ew",padx=12,pady=4)
        self.message=label(self.body,theme,"",font="small",bg=WHITE,fg=MUTED,wraplength=600)
        self.message.grid(row=6,column=0,sticky="ew",padx=12)
        footer=tk.Frame(self.body,bg=WHITE)
        footer.grid(row=7,column=0,sticky="ew",padx=12,pady=10)
        self.prev=button(footer,"이전",lambda:self.load(self._period,self.offset-LIMIT),variant="secondary")
        self.prev.pack(side="left")
        self.next=button(footer,"다음",lambda:self.load(self._period,self.offset+LIMIT),variant="secondary")
        self.next.pack(side="left",padx=5)
        button(footer,"닫기",self.cancel,variant="secondary").pack(side="right")
        self.refresh()

    def _before_calendar(self,picker):
        for other in self.pickers:
            if other is not picker:
                other.close()
        try:
            self.authorize()
            return True
        except AuthError:
            self.cancel()
            return False

    def _detail(self,_event=None):
        selection=self.table.selected_ids()
        item=self._rows.get(selection[0]) if selection else None
        value=""
        if item is not None:
            try:
                self.authorize()
            except AuthError:
                self.cancel()
                return
            a=item.assignment
            value=(f"카드 UUID: {a.card_id} | 할당 ID: {a.assignment_id}\n"
                   f"할당: {item.assigned_by_label} · {EVENT_LABELS.get(item.assignment_event,'기존 이력')} / 회수: {item.returned_by_label}\n"
                   f"회수 사유: {a.return_reason or '—'}")
        self.detail.configure(state="normal")
        self.detail.delete("1.0","end")
        self.detail.insert("1.0",value)
        self.detail.configure(state="disabled")

    def _buttons(self,ready=False):
        self.prev.state(["!disabled" if ready and self.offset>0 else "disabled"])
        self.next.state(["!disabled" if ready and self.offset+LIMIT<self.total else "disabled"])
        if self.employee is not None:
            for widget,ok in ((self.assign_button,self.target is None),(self.new_button,self.target is None and self.lock_factory is not None),
                              (self.revoke_button,self.target is not None)):
                widget.state(["!disabled" if ready and ok and not self.mutating else "disabled"])

    def refresh(self):
        return self.load((self.start.get(),self.end.get()),0)

    def reset(self):
        self.start.set("");self.end.set("")
        return self.refresh()

    def load(self,period,offset):
        if offset<0:
            return False
        for picker in self.pickers:
            picker.close()
        self._loaded=False
        self._rows={};self.target=None
        self.offset=self.total=0
        self.table.set_rows(())
        self._detail()
        self.current.configure(text="")
        try:
            self.authorize()
            if self.employee is not None:
                self.target=self.operation("employee_card_target",self.employee.employee_id)
                self.current.configure(text="현재 카드: "+(card_label(self.target.card) if self.target else "미할당"))
            elif self.card_id is not None:
                target=self.operation("assignment_target",self.card_id)
                self.current.configure(text="선택 카드: "+card_label(target.card))
            result=self.operation("history_details",card_id=self.card_id,
                employee_id=self.employee.employee_id if self.employee else None,
                start=period[0],end=period[1],limit=LIMIT,offset=offset)
            self._period,self.offset,self.total=period,result.offset,result.total
            self._rows={item.assignment.assignment_id:item for item in result.items}
            self.table.set_rows((key,history_values(item)) for key,item in self._rows.items())
            self.message.configure(text=f"총 {result.total}건 · {self.offset//LIMIT+1}/{max(1,(self.total+LIMIT-1)//LIMIT)} 페이지 · 관리 번호와 이름은 현재 정보 기준",fg=MUTED)
            self._loaded=True
            self._buttons(True)
            return True
        except AuthError:
            self.cancel()
            return False
        except RfidCardError as exc:
            self.message.configure(text=str(exc),fg=DANGER)
        except Exception:
            self.message.configure(text="카드 이력 조회 실패. DB 상태를 확인하세요.",fg=DANGER)
        self._buttons()
        return False

    def assign(self,new):
        if self.employee is None or self.target is not None or self.mutating:
            return
        self.mutating=True
        self._buttons()
        try:
            self.authorize()
            if new:
                if self.lock_factory is None:
                    return
                lock=self.lock_factory()
                try:
                    lock.acquire()
                    choice=NewCardDraftDialog(self,self.theme,branch=self.branch,authorize=self.authorize).show()
                finally:
                    lock.close()
            else:
                choice=CardChoiceDialog(self,self.theme,operation=self.operation,authorize=self.authorize).show()
            if choice is None or not _exists(self):
                return
            if not confirm_save(self,self.theme,"선택한 카드를 이 직원에게 할당하시겠습니까?"):
                return
            if not _exists(self):
                return
            self.authorize()
            if new:
                self.operation("register_and_assign",self.employee.employee_id,choice,
                               expected_employee_revision=self.employee.revision)
            else:
                self.operation("assign",choice.card_id,self.employee.employee_id,expected_card=choice,
                               expected_employee_revision=self.employee.revision)
            self.changed=True
            if self.refresh():
                self.message.configure(text="카드 할당 완료",fg=SUCCESS)
        except AlreadyRunning:
            self._error("직원용 CLI/GUI를 정상 종료한 뒤 신규 카드를 읽으세요.")
        except AuthError:
            self.cancel()
        except RfidCardError as exc:
            self._error(str(exc))
        except Exception:
            self._error("카드 저장 결과를 다시 조회하세요.")
        finally:
            self.mutating=False
            if _exists(self):
                self.refresh_buttons()

    def revoke(self):
        target=self.target
        if self.employee is None or target is None or self.mutating:
            return
        self.mutating=True
        self._buttons()
        try:
            self.authorize()
            reason=ask_text(self,self.theme,"카드 회수 사유를 입력하세요. 개인정보·UID는 입력하지 마세요.",title="카드 회수",max_length=500)
            if not reason or not _exists(self):
                return
            if not confirm_save(self,self.theme,"현재 카드를 회수하시겠습니까? 기존 출퇴근 기록은 유지됩니다."):
                return
            if not _exists(self):
                return
            self.authorize()
            self.operation("revoke",target.card.card_id,expected_assignment_id=target.assignment.assignment_id,
                           reason=reason,expected_card=target.card)
            self.changed=True
            if self.refresh():
                self.message.configure(text="카드 회수 완료",fg=SUCCESS)
        except AuthError:
            self.cancel()
        except RfidCardError as exc:
            self._error(str(exc))
        except Exception:
            self._error("카드 회수 결과를 다시 조회하세요.")
        finally:
            self.mutating=False
            if _exists(self):
                self.refresh_buttons()

    def refresh_buttons(self):
        # Keep mutation buttons disabled after a failed load; refresh explicitly.
        self._buttons(getattr(self,"_loaded",False))

    def _error(self,message):
        if _exists(self):
            self.message.configure(text=message,fg=DANGER)

    def destroy(self):
        self._closing_history=True
        for picker in self.pickers:
            picker.close()
        self._rows={};self.target=None;self.employee=None
        super().destroy()
