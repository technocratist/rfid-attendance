"""STEP 20.3–20.7: branch-scoped card registry, registration and assignment."""
import tkinter as tk

from app.gui.components import button, label, entry, combobox, panel
from app.gui.components.table import DataTable, TableColumn
from app.gui.components.dialogs import confirm_save, _exists
from app.gui.card_registration import RegistrationCapture
from app.gui.card_assignment import CardAssignmentForm, MODES, check_action
from app.gui.card_state import CardStateForm, MODES as STATE_MODES
from app.gui.pages.base import BasePage
from app.gui.pages.placeholder import PlaceholderPage
from app.gui.styles import BG, WHITE, MUTED, SUCCESS, DANGER, NOTE_INK
from app.models.auth import AuthError
from app.models.employee import WORKPLACES
from app.models.rfid_card import RfidCardInput, mask_uid, RfidCardError, RfidCardConflict, CARD_STATUS_LABELS, LIVE_CARD_STATUSES, INCIDENT_STATUSES, CardStateError
from app.services.rfid_card_policy import registration
from scripts.windows_autostart import AlreadyRunning

STATUS = CARD_STATUS_LABELS
ALL_MODES={**MODES,**STATE_MODES}
DISPLAY = {"AVAILABLE":"할당 가능","ASSIGNED":"할당 완료","EMPLOYEE_INACTIVE":"직원 비활성", **STATUS}
STATUS_FILTERS = {"전체":None, **{v:k for k,v in STATUS.items()}}
ASSIGN_FILTERS = {"전체":None,"할당 완료":True,"미할당":False}
WORKPLACE_FILTERS = {"전체":None, **{v:k for k,v in WORKPLACES.items()}, "미지정 직원":""}
INITIAL_STATUS = {STATUS[k]:k for k in ("ENABLED","DISABLED")}
PAGE_LIMIT = 50
COLUMNS = (
    TableColumn("uid","카드 UID",180,120,stretch=False),
    TableColumn("number","관리 번호",115,85,stretch=False),
    TableColumn("employee","할당 직원",140,90),
    TableColumn("employee_code","사번",90,65,stretch=False),
    TableColumn("workplace","직원 소속 지점",210,130),
    TableColumn("status","카드 상태",100,80,stretch=False),
    TableColumn("assignment","할당 상태",105,80,stretch=False),
    TableColumn("display","사용 상태",125,85,stretch=False),
)


def row_values(item, *, reveal_uid=False):
    card = item.card
    return (card.uid if reveal_uid else mask_uid(card.uid), card.card_number, item.employee_name or "—",
            item.employee_code or "—", WORKPLACES.get(item.workplace_code,item.workplace_code or "—"),
            STATUS.get(card.status,card.status), "할당 완료" if item.assignment else "미할당",
            DISPLAY.get(item.display_status,item.display_status))


class CardRegistrationForm(tk.Frame):
    def __init__(self, parent, theme, *, branch, save, cancel):
        super().__init__(parent,bg=WHITE,highlightthickness=1,highlightbackground="#DCE3ED")
        self.saving = False
        self._scan_focus_job = None
        self.columnconfigure(1,weight=1)
        label(self,theme,"RFID 카드 신규 등록",font="card",bg=WHITE).grid(
            row=0,column=0,columnspan=3,sticky="ew",padx=18,pady=(16,8))
        label(self,theme,"카드 등록 모드 · 출퇴근 프로그램 실행 잠금 적용",fg=NOTE_INK,bg=WHITE).grid(
            row=1,column=0,columnspan=3,sticky="ew",padx=18,pady=(0,8))
        self.uid = tk.StringVar(self)
        self.number = tk.StringVar(self)
        self.status = tk.StringVar(self,value="사용 가능")
        label(self,theme,"출퇴근 DB 지점",bg=WHITE).grid(row=2,column=0,sticky="w",padx=18,pady=6)
        label(self,theme,f"{branch[1]} ({branch[0]})",bg=WHITE).grid(row=2,column=1,columnspan=2,sticky="w",pady=6)
        label(self,theme,"카드 UID *",bg=WHITE).grid(row=3,column=0,sticky="w",padx=18,pady=6)
        self.uid_field = entry(self,theme,textvariable=self.uid,state="readonly",width=20)
        self.uid_field.grid(row=3,column=1,sticky="ew",pady=6)
        self.scan_button = button(self,"UID 읽기 / 다시 읽기",self.start_scan,variant="secondary")
        self.scan_button.grid(row=3,column=2,sticky="e",padx=18,pady=6)
        self.hint = label(self,theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=550)
        self.hint.grid(row=4,column=1,columnspan=2,sticky="ew",padx=(0,18),pady=4)
        self.capture = RegistrationCapture(windowing_system=str(self.tk.call("tk","windowingsystem")),
            on_uid=self.uid.set,on_status=self._scan_status)
        self.uid_field.bind("<KeyPress>",self.capture.key)
        self.uid_field.bind("<FocusOut>",self.capture.focus_lost)
        self.uid_field.bind("<Button-1>",lambda _e: self.uid_field.focus_set(),add="+")
        label(self,theme,"카드 관리 번호 *",bg=WHITE).grid(row=5,column=0,sticky="w",padx=18,pady=6)
        self.number_field = entry(self,theme,textvariable=self.number,width=20)
        self.number_field.grid(row=5,column=1,columnspan=2,sticky="ew",padx=(0,18),pady=6)
        label(self,theme,"카드 상태",bg=WHITE).grid(row=6,column=0,sticky="w",padx=18,pady=6)
        self.status_field = combobox(self,theme,values=INITIAL_STATUS,textvariable=self.status,width=20)
        self.status_field.grid(row=6,column=1,columnspan=2,sticky="ew",padx=(0,18),pady=6)
        label(self,theme,"카드를 태그할 때는 UID 입력칸에 포커스를 두세요. 저장 전 UID와 관리 번호를 확인하세요.",
              font="small",fg=MUTED,bg=WHITE,wraplength=550).grid(
            row=7,column=0,columnspan=3,sticky="ew",padx=18,pady=8)
        self.error = label(self,theme,"",font="small",fg=DANGER,bg=WHITE,wraplength=550)
        self.error.grid(row=8,column=0,columnspan=3,sticky="ew",padx=18,pady=4)
        actions = tk.Frame(self,bg=WHITE)
        actions.grid(row=9,column=0,columnspan=3,sticky="ew",padx=18,pady=(5,16))
        self.save_button = button(actions,"저장",save)
        self.save_button.pack(side="right")
        button(actions,"취소",cancel,variant="secondary").pack(side="right",padx=8)
        # Reader Enter never triggers a save. Explicit mouse/Space confirmation.
        for widget in (self.number_field,self.status_field,self.save_button,self.scan_button):
            for key in ("<Return>","<KP_Enter>"):
                widget.bind(key,lambda _e: "break")
        self.bind("<Escape>",lambda _e: cancel())

    def _scan_status(self,message,valid):
        self.hint.configure(text=message,fg=SUCCESS if valid else NOTE_INK)
        if not self.saving:
            self.save_button.state(["!disabled" if valid else "disabled"])

    def start_scan(self):
        if self.saving:
            return
        self.capture.reset()
        self.uid_field.focus_set()
        # Retry after the triggering ttk click completes (not a global focus
        # grab). This mirrors the employee GUI's Windows HID focus workaround.
        if self._scan_focus_job is None:
            self._scan_focus_job = self.after_idle(self._confirm_scan_focus)

    def _confirm_scan_focus(self):
        self._scan_focus_job = None
        if self.saving or self.capture.closed or not self.winfo_viewable():
            return
        active = self.focus_displayof()
        if active is not None and active.winfo_toplevel() == self.winfo_toplevel():
            self.uid_field.focus_set()

    def data(self):
        return registration(RfidCardInput(self.uid.get(),self.number.get(),
                                          INITIAL_STATUS.get(self.status.get(),"")))

    def destroy(self):
        if self._scan_focus_job is not None:
            self.after_cancel(self._scan_focus_job)
            self._scan_focus_job = None
        self.capture.close()
        self.uid.set("")
        self.number.set("")
        super().destroy()


class CardsPage(PlaceholderPage):
    def __init__(self,parent,theme,spec,navigate,*,operation=None,authorize=None,lock_factory=None):
        self.operation,self.authorize,self.lock_factory = operation,authorize,lock_factory
        self.form = self._lock = self._branch = None
        self.history_dialog=None
        self._visible = False
        self._offset = self._total = 0
        self._criteria = {}
        self._items = {}
        self._uid_visible = False
        if operation is None:
            super().__init__(parent,theme,spec,navigate)
            return
        BasePage.__init__(self,parent,theme,spec,navigate)
        self.columnconfigure(0,weight=1)
        self.rowconfigure(0,weight=1)
        self.list_panel = tk.Frame(self,bg=BG)
        self.list_panel.grid(row=0,column=0,sticky="nsew")
        self.list_panel.columnconfigure(0,weight=1)
        self.list_panel.rowconfigure(2,weight=1)
        toolbar = panel(self.list_panel)
        toolbar.grid(row=0,column=0,sticky="ew")
        toolbar.columnconfigure(0,weight=1)
        self.branch_label = label(toolbar,theme,"",font="section",bg=WHITE)
        self.branch_label.grid(row=0,column=0,sticky="w",padx=12,pady=10)
        self.new_button = button(toolbar,"카드 신규 등록",self.open_new)
        self.new_button.grid(row=0,column=1,sticky="e",padx=12,pady=10)
        actions=tk.Frame(toolbar,bg=WHITE)
        actions.grid(row=1,column=0,columnspan=2,sticky="ew",padx=12,pady=(0,8))
        self.available_button=button(actions,"미할당 카드 조회",self.show_available,variant="secondary")
        self.available_button.pack(side="left")
        self.reassign_button=button(actions,"재할당",lambda:self.open_assignment("reassign"),variant="secondary")
        self.revoke_button=button(actions,"회수",lambda:self.open_assignment("revoke"),variant="secondary")
        self.assign_button=button(actions,"할당",lambda:self.open_assignment("assign"))
        for widget in (self.reassign_button,self.revoke_button,self.assign_button):
            widget.pack(side="right",padx=(6,0))
        state_actions=tk.Frame(toolbar,bg=WHITE)
        state_actions.grid(row=2,column=0,columnspan=2,sticky="ew",padx=12,pady=(0,8))
        self.state_button=button(state_actions,"활성화 / 비활성화",lambda:self.open_state("state"),variant="secondary")
        self.incident_button=button(state_actions,"분실·파손·불량",lambda:self.open_state("incident"),variant="secondary")
        self.replacement_button=button(state_actions,"대체 카드 지급",lambda:self.open_state("replacement"),variant="secondary")
        self.history_button=button(state_actions,"할당 이력",self.open_history,variant="secondary")
        for widget in (self.state_button,self.incident_button,self.replacement_button,self.history_button):
            widget.pack(side="left",padx=(0,6))
            for key in ("<Return>","<KP_Enter>"):
                widget.bind(key,lambda _e:"break")
        self.copy_uid_button=button(state_actions,"UID 복사",self.copy_uid,variant="secondary")
        self.copy_uid_button.pack(side="right")
        for key in ("<Return>","<KP_Enter>"):
            self.copy_uid_button.bind(key,lambda _e:"break")
        # A reader's Enter must never initiate an assignment mutation.
        for widget in (self.assign_button,self.revoke_button,self.reassign_button):
            for key in ("<Return>","<KP_Enter>"):
                widget.bind(key,lambda _e:"break")
        filters = tk.Frame(self.list_panel,bg=BG)
        filters.grid(row=1,column=0,sticky="ew",pady=8)
        filters.columnconfigure(1,weight=1)
        self.keyword = tk.StringVar(self)
        self.status = tk.StringVar(self,value="전체")
        self.assigned = tk.StringVar(self,value="전체")
        self.workplace = tk.StringVar(self,value="전체")
        self.search_label=label(filters,theme,"번호 · 직원",font="small")
        self.search_label.grid(row=0,column=0,sticky="w",padx=(0,6))
        self.search_entry = entry(filters,theme,textvariable=self.keyword,width=16)
        self.search_entry.grid(row=0,column=1,sticky="ew",padx=(0,8),pady=4)
        self.search_entry.bind("<Return>",lambda _e: self.refresh())
        self.search_button = button(filters,"검색 / 새로고침",self.refresh)
        self.search_button.grid(row=0,column=2,sticky="ew",padx=4)
        button(filters,"초기화",self.reset,variant="secondary").grid(row=0,column=3,sticky="ew",padx=4)
        filter_row = tk.Frame(filters,bg=BG)
        filter_row.grid(row=1,column=0,columnspan=4,sticky="ew",pady=4)
        for i,(title,variable,values,width) in enumerate((
            ("카드 상태",self.status,STATUS_FILTERS,12),
            ("할당 상태",self.assigned,ASSIGN_FILTERS,12),
            ("직원 소속 지점",self.workplace,WORKPLACE_FILTERS,22),
        )):
            label(filter_row,theme,title,font="small").grid(row=0,column=2*i,sticky="w",padx=(0,4))
            widget=combobox(filter_row,theme,values=values,textvariable=variable,width=width)
            widget.grid(row=0,column=2*i+1,sticky="ew",padx=(0,12))
            widget.bind("<<ComboboxSelected>>",lambda _e: self.refresh())
        filter_row.columnconfigure(5,weight=1)
        self.table = DataTable(self.list_panel,COLUMNS,height=12)
        self.table.grid(row=2,column=0,sticky="nsew")
        self.table.tree.bind("<<TreeviewSelect>>",lambda _e:self._buttons())
        for col in COLUMNS:
            self.table.tree.heading(col.key,command=lambda key=col.key:self.sort_column(key))
        for state,color in (("ASSIGNED",SUCCESS),("AVAILABLE",MUTED),("DISABLED",NOTE_INK),
                            ("LOST",DANGER),("DAMAGED",DANGER),("DEFECTIVE",DANGER),("RETIRED",MUTED),("EMPLOYEE_INACTIVE",NOTE_INK)):
            self.table.tree.tag_configure(state,foreground=color)
        bottom = tk.Frame(self.list_panel,bg=BG)
        bottom.grid(row=3,column=0,sticky="ew",pady=(8,0))
        bottom.columnconfigure(0,weight=1)
        self.message = label(bottom,theme,"",font="small",wraplength=440)
        self.message.grid(row=0,column=0,sticky="ew")
        self.prev_button = button(bottom,"이전",lambda: self.turn_page(-1),variant="secondary")
        self.next_button = button(bottom,"다음",lambda: self.turn_page(1),variant="secondary")
        self.prev_button.grid(row=0,column=1,padx=4)
        self.next_button.grid(row=0,column=2,padx=4)
        self._buttons()

    def _ready(self):
        return self.operation is not None and self._visible and self.form is None

    def _message(self,text,color=MUTED):
        self.message.configure(text=text,fg=color)

    def _selected_card(self):
        items=self.__dict__.get("_items",{})
        if not items:
            return None
        selection=self.table.tree.selection()
        return items.get(selection[0]) if len(selection)==1 else None

    def _buttons(self):
        ready = self._ready()
        for widget,enabled in ((self.new_button,ready and self._branch is not None),
                               (self.prev_button,ready and self._offset>0),
                               (self.next_button,ready and self._offset+PAGE_LIMIT<self._total)):
            widget.state(["!disabled" if enabled else "disabled"])
        # Headless fixture pages from earlier steps do not contain these widgets.
        available=self.__dict__.get("available_button")
        if available is None:
            return
        item=self._selected_card() if ready and self._branch is not None else None
        assigned=item is not None and item.assignment is not None
        enabled=item is not None and item.card.status=="ENABLED"
        for widget,okay in ((available,ready),
                            (self.assign_button,enabled and not assigned),
                            (self.revoke_button,assigned),
                            (self.reassign_button,enabled and assigned)):
            widget.state(["!disabled" if okay else "disabled"])

        if self.__dict__.get("copy_uid_button") is not None:
            allowed=item is not None and self.__dict__.get("_uid_visible",False)
            self.copy_uid_button.state(["!disabled" if allowed else "disabled"])
        if self.__dict__.get("history_button") is not None:
            self.history_button.state(["!disabled" if item is not None else "disabled"])
        if self.__dict__.get("state_button") is not None:
            live=item is not None and item.card.status in LIVE_CARD_STATUSES
            incident=item is not None and item.card.status in INCIDENT_STATUSES
            for widget,okay in ((self.state_button,live),(self.incident_button,live),
                               (self.replacement_button,incident)):
                widget.state(["!disabled" if okay else "disabled"])

    def _set_uid_visible(self, allowed):
        self._uid_visible = allowed is True
        if self.__dict__.get("search_label") is not None:
            self.search_label.configure(text="UID · 번호 · 직원" if self._uid_visible else "번호 · 직원")

    def copy_uid(self):
        if not self._ready() or not self.__dict__.get("_uid_visible",False):
            return False
        item=self._selected_card()
        if item is None:
            return False
        try:
            uid=self.operation("uid_for_copy",item.card.card_id)
            # Service rechecks the active session and branch on every copy.
            if not self._ready():
                return False
            self.clipboard_clear()
            self.clipboard_append(uid)
        except AuthError:
            self._message("관리자 세션을 확인할 수 없습니다.",DANGER)
            return False
        except RfidCardError as exc:
            self._message(str(exc),DANGER)
            return False
        except Exception:
            self._message("UID를 복사하지 못했습니다.",DANGER)
            return False
        self._message("선택한 카드 UID를 복사했습니다.",SUCCESS)
        return True

    def _load(self,criteria,offset):
        if not self._ready():
            return False
        self._branch = None
        self._items = {}
        self._set_uid_visible(False)
        self.branch_label.configure(text="")
        self.table.set_rows(())
        self._offset = self._total = 0
        try:
            branch = self.operation("branch_info")
            result = self.operation("search",**criteria,limit=PAGE_LIMIT,offset=offset)
            if offset and not result.items:
                result = self.operation("search",**criteria,limit=PAGE_LIMIT,offset=0)
        except AuthError:
            self._message("관리자 세션을 확인할 수 없습니다.",DANGER)
            self._buttons()
            return False
        except RfidCardError as exc:
            self._message(str(exc),DANGER)
            self._buttons()
            return False
        except Exception:
            self._message("카드 명부를 조회할 수 없습니다.",DANGER)
            self._buttons()
            return False
        self._branch = branch
        self.branch_label.configure(text=f"출퇴근 DB 지점: {branch[1]} ({branch[0]})")
        self._criteria = dict(criteria)
        self._offset,self._total = result.offset,result.total
        self._items={item.card.card_id:item for item in result.items}
        self._set_uid_visible(getattr(result,"uid_visible",False))
        self.table.set_rows((item.card.card_id,row_values(item,reveal_uid=self._uid_visible)) for item in result.items)
        for i,item in enumerate(result.items):
            self.table.tree.item(item.card.card_id,tags=("admin_odd" if i%2 else "admin_even",item.display_status))
        self._message(f"검색 결과 {result.total}장 · {result.offset//PAGE_LIMIT+1} / {max(1,(result.total+PAGE_LIMIT-1)//PAGE_LIMIT)} 페이지")
        for col in COLUMNS:
            arrow = (" ▼" if criteria.get("descending") else " ▲") if col.key==criteria.get("sort_by","number") else ""
            self.table.tree.heading(col.key,text=col.title+arrow)
        self._buttons()
        return True

    def refresh(self):
        if not self._ready():
            return False
        return self._load(dict(keyword=self.keyword.get(),status=STATUS_FILTERS[self.status.get()],
            assigned=ASSIGN_FILTERS[self.assigned.get()],workplace=WORKPLACE_FILTERS[self.workplace.get()],
            sort_by=self._criteria.get("sort_by","number"),descending=self._criteria.get("descending",False)),0)

    def reset(self):
        if not self._ready():
            return False
        self.keyword.set("")
        for variable in (self.status,self.assigned,self.workplace):
            variable.set("전체")
        self._criteria = {}
        return self.refresh()

    def sort_column(self,key):
        if not self._ready() or key not in {c.key for c in COLUMNS}:
            return False
        if key == "uid" and not self.__dict__.get("_uid_visible",False):
            self._message("UID 정렬은 최고 관리자만 가능합니다.")
            return False
        criteria = dict(self._criteria)
        criteria.update(sort_by=key,descending=not criteria.get("descending",False)
                        if key==criteria.get("sort_by","number") else False)
        return self._load(criteria,0)

    def turn_page(self,direction):
        offset=self._offset+direction*PAGE_LIMIT
        if direction not in (-1,1) or not 0<=offset<self._total:
            return False
        return self._load(self._criteria,offset)

    def show_available(self):
        if not self._ready():
            return False
        self.keyword.set("")
        self.status.set("사용 가능")
        self.assigned.set("미할당")
        self.workplace.set("전체")
        return self.refresh()

    def open_assignment(self,mode):
        if not self._ready() or self._branch is None or mode not in MODES:
            return False
        item=self._selected_card()
        if item is None:
            self._message("작업할 카드를 선택하세요.",DANGER)
            return False
        try:
            self.authorize()
            target=self.operation("assignment_target",item.card.card_id)
            if target.card!=item.card or target.assignment!=item.assignment:
                raise RfidCardConflict()
            check_action(mode,target)
            self.form=CardAssignmentForm(self,self.theme,mode=mode,target=target,
                operation=self.operation,save=self.submit_assignment,cancel=self.cancel_assignment)
            self.list_panel.grid_remove()
            self.form.grid(row=0,column=0,sticky="nsew" if mode!="revoke" else "new")
            self.form.start()
            return True
        except AuthError:
            self._close_form()
            self._message("관리자 세션을 확인할 수 없습니다.",DANGER)
        except RfidCardConflict as exc:
            self._close_form()
            self.refresh()
            self._message(str(exc),DANGER)
        except RfidCardError as exc:
            self._close_form()
            self._message(str(exc),DANGER)
        except Exception:
            self._close_form()
            self._message("카드 할당 화면을 열 수 없습니다.",DANGER)
        return False

    def open_state(self,mode):
        if not self._ready() or self._branch is None or mode not in STATE_MODES:
            return False
        item=self._selected_card()
        if item is None:
            return False
        try:
            self.authorize()
            info=self.operation("incident_target",item.card.card_id)
            if info.target.card!=item.card or info.target.assignment!=item.assignment:
                raise RfidCardConflict()
            if mode=="replacement" and not info.replacement_possible:
                raise CardStateError("대체 카드 지급 대상이 없거나 이미 처리되었습니다.")
            if mode!="replacement" and item.card.status not in LIVE_CARD_STATUSES:
                raise CardStateError("사용 가능·비활성 카드만 상태를 변경할 수 있습니다.")
            self.form=CardStateForm(self,self.theme,mode=mode,info=info,operation=self.operation,
                                    save=self.submit_assignment,cancel=self.cancel_assignment)
            self.list_panel.grid_remove()
            self.form.grid(row=0,column=0,sticky="nsew")
            self.form.start()
            return True
        except AuthError:
            self._close_form()
            self._message("관리자 세션을 확인할 수 없습니다.",DANGER)
        except RfidCardConflict as exc:
            self._close_form();self.refresh();self._message(str(exc),DANGER)
        except RfidCardError as exc:
            self._close_form();self._message(str(exc),DANGER)
        except Exception:
            self._close_form();self._message("카드 상태 관리 화면을 열 수 없습니다.",DANGER)
        return False

    def cancel_assignment(self):
        self._close_form()
        if self._visible:
            self._message("카드 작업이 취소되었습니다.")

    def submit_assignment(self):
        form=self.form
        if not self._visible or form is None or self._lock is not None or form.saving:
            return False
        try:
            self.authorize()
            command=form.request()
        except AuthError:
            self.cancel_assignment()
            return False
        except RfidCardError as exc:
            form.error.configure(text=str(exc))
            return False
        except Exception:
            form.error.configure(text="카드 작업 정보를 확인하세요.")
            return False
        form.set_busy(True)
        try:
            if not confirm_save(form,self.theme,command.confirmation(),title=f"{ALL_MODES[command.mode]} 확인"):
                return False
            # A nested modal event loop can process logout/navigation. Never
            # use a closed form or a session that changed during confirmation.
            if self.form is not form or not self._visible or self._lock is not None:
                return False
            self.authorize()
            command.execute(self.operation)
        except AuthError:
            self.cancel_assignment()
            return False
        except RfidCardConflict as exc:
            self._close_form()
            self.refresh()
            self._message(str(exc),DANGER)
            return False
        except RfidCardError as exc:
            if self.form is form:
                form.error.configure(text=str(exc))
            return False
        except Exception:
            if self.form is form:
                form.error.configure(text="카드 작업을 저장할 수 없습니다. DB 상태를 확인하세요.")
            return False
        finally:
            if self.form is form:
                form.set_busy(False)
        self._close_form()
        # The mutation has committed. A subsequent read failure cannot turn
        # success into a failed/duplicate mutation. Keep the current filters.
        done=f"{ALL_MODES[command.mode]} 완료"
        if self.refresh():
            if command.target.card.card_id not in self._items:
                done+=" · 현재 검색 조건에서 카드가 제외되었을 수 있습니다."
            else:
                self.table.tree.selection_set(command.target.card.card_id)
                self.table.tree.see(command.target.card.card_id)
                self._buttons()
            self._message(done,SUCCESS)
        else:
            self._message(done+" · 명부 갱신 실패, 새로고침하세요.",NOTE_INK)
        return True

    def open_history(self):
        if not self._ready() or self.history_dialog is not None:
            return False
        item=self._selected_card()
        if item is None:
            return False
        try:
            self.authorize()
            from app.gui.card_history import CardHistoryDialog
            dialog=CardHistoryDialog(self,self.theme,operation=self.operation,authorize=self.authorize,card_id=item.card.card_id)
            self.history_dialog=dialog
            dialog.show()
            return True
        except AuthError:
            self._message("관리자 세션을 확인할 수 없습니다.",DANGER)
        except Exception:
            self._message("카드 이력을 열 수 없습니다.",DANGER)
        finally:
            self.history_dialog=None
        return False

    def open_new(self):
        if not self._ready() or self._branch is None:
            return False
        try:
            self.authorize()
            lock = self.lock_factory()
            lock.acquire()
            self._lock = lock
            self.form = CardRegistrationForm(self,self.theme,branch=self._branch,save=self.save,cancel=self.cancel)
            self.list_panel.grid_remove()
            self.form.grid(row=0,column=0,sticky="new")
            self.form.start_scan()
            return True
        except AlreadyRunning:
            self._message("직원용 CLI/GUI 또는 다른 카드 등록 화면이 실행 중입니다. 직원용 프로그램을 정상 종료한 뒤 다시 시도하세요.",DANGER)
        except AuthError:
            self._message("관리자 세션을 확인할 수 없습니다.",DANGER)
        except Exception:
            self._message("카드 등록 모드를 시작할 수 없습니다. 실행 잠금 및 시스템 상태를 확인하세요.",DANGER)
        self._close_form()
        self._buttons()
        return False

    def _close_form(self):
        form,self.form = self.form,None
        lock,self._lock = self._lock,None
        try:
            if form is not None:
                form.destroy()
        finally:
            try:
                if lock is not None:
                    lock.close()
            finally:
                if self.operation is not None and self._visible:
                    self.list_panel.grid()
                    self._buttons()

    def cancel(self):
        self._close_form()
        if self._visible:
            self._message("카드 등록 모드 종료 · 직원용 프로그램 실행 가능")

    def save(self):
        form = self.form
        if not self._visible or form is None or self._lock is None or form.saving:
            return False
        try:
            self.authorize()
            data = form.data()
        except AuthError:
            self.cancel()
            return False
        except RfidCardError as exc:
            form.error.configure(text=str(exc))
            return False
        form.saving = True
        form.save_button.state(["disabled"])
        try:
            if not confirm_save(form,self.theme,"UID 및 관리 번호를 확인했습니다. 신규 카드를 등록하시겠습니까?"):
                return False
            if self.form is not form or not self._visible or self._lock is None:
                return False
            self.operation("register",data)
        except AuthError:
            self.cancel()
            return False
        except RfidCardError as exc:
            if self.form is form:
                form.error.configure(text=str(exc))
            return False
        except Exception:
            if self.form is form:
                form.error.configure(text="카드를 저장할 수 없습니다. DB 상태를 확인하세요.")
            return False
        finally:
            if self.form is form:
                form.saving=False
                form.save_button.state(["!disabled" if form.uid.get() else "disabled"])
        self._close_form()
        # Newly added item may be hidden by old filters. Reset for clear results.
        if self.reset():
            self._message(f"카드 등록 완료 · 검색 결과 {self._total}장 · 직원용 프로그램 실행 가능",SUCCESS)
        else:
            self._message("카드 등록 완료 · 명부 갱신 실패, 새로고침하세요.",NOTE_INK)
        return True

    def on_show(self):
        if self.operation is not None:
            self._visible=True
            self.refresh()

    def on_hide(self):
        self._visible=False
        dialog=self.__dict__.get("history_dialog")
        self.history_dialog=None
        if _exists(dialog):
            dialog.destroy()
        self._close_form()
        if self.operation is not None:
            self._branch=None
            self._items={}
            self._set_uid_visible(False)
            self.table.set_rows(())
            self._offset=self._total=0
            self._buttons()

    def on_close(self):
        self.on_hide()
        if self.operation is not None:
            self.keyword.set("")
            self._criteria={}
