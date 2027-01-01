"""STEP 22-B PART 2-B: authenticated personal calendar, embedded in source page."""
import tkinter as tk
from app.gui.schedule_calendar_policy import transfer_lines, split_hours, color_rows
from app.gui.pages.overall_schedule_calendar import OverallScheduleCalendar
from app.gui.components import label,button
from app.gui.components.table import DataTable,TableColumn
from app.gui.components.staffing_timeline import StaffingTimeline
from app.gui.styles import WHITE, MUTED, BLUE, DANGER, BORDER
from app.gui.schedule_calendar_policy import CalendarNavigation, STATUS_LABELS, duration
from app.gui.employee_calendar_policy import (
    personal_view, individual_cells, EMPLOYEE_DAY_COLORS, employee_heading,
    selected_contract, contract_text, month_summary, day_note, personal_rows,
)
from app.infrastructure.system_clock import today_kst
from app.models.auth import AuthError
from app.models.calendar_query import CalendarQueryCriteria
from app.models.work_schedule import WorkScheduleError

COLUMNS=(TableColumn("kind","유형",110,80),TableColumn("work","예정 근무 구간",165,115),
         TableColumn("break","휴게 구간",150,100),TableColumn("gross","체류",70,60),
         TableColumn("net","순근무",75,60),TableColumn("state","상태",130,90))


class EmployeeScheduleCalendar(OverallScheduleCalendar):
    """Shared month controls and responsive layout, exact employee scope only.

    Owner chooses the source screen and destroys this child on return/hide.
    Editing is delegated to the same authorized operation as the overall calendar.
    """
    def __init__(self,parent,theme,spec,navigate,*,employee_id,query_loader,authorize,
                 on_back,initial_date=None,today=today_kst,edit_operation=None,substitution_operation=None,comparison_loader=None,attendance_factory=None):
        self.employee_id=employee_id
        self.on_back=on_back
        self._person=None
        super().__init__(parent,theme,spec,navigate,query_loader=query_loader,
                         authorize=authorize,today=today,show_filters=False,edit_operation=edit_operation,substitution_operation=substitution_operation,
                comparison_loader=comparison_loader,attendance_factory=attendance_factory)
        if initial_date is not None:
            self.nav=CalendarNavigation.at(initial_date)
        row=tk.Frame(self.filters_panel,bg=WHITE)
        row.grid(row=3,column=0,sticky="ew",padx=8,pady=(3,7))
        row.columnconfigure(0,weight=1)
        self.identity=label(row,theme,"직원 상세 달력",font="section",bg=WHITE,wraplength=480)
        self.identity.grid(row=0,column=0,sticky="ew")
        self.identity.bind("<Configure>",lambda e:self.identity.configure(wraplength=max(100,e.width-4)))
        self.back_button=button(row,"돌아가기",self.back,variant="secondary")
        self.back_button.grid(row=0,column=1,sticky="e",padx=(6,0))
        self._set_month_controls()
        for w in self.day_buttons:
            # Keep the complete date accessible even in a narrow pane.
            w.configure(height=5)
            w.bind("<Configure>",lambda e:e.widget.configure(wraplength=max(45,e.width-8)),add="+")

    def back(self):
        if not self._visible:return False
        try:self.authorize()
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        return self.on_back()

    def _calendar_hint(self):
        return "날짜 클릭: 상세 일정 · +N: 추가 근무 구간"

    def _legend_items(self):
        return tuple((caption,EMPLOYEE_DAY_COLORS[key]) for key,caption in (
            ("normal","정상"),("extra","추가"),("substitute","대타"),("off","휴무"),
            ("cancelled","취소·대체"),("outside","계약·재직 외"),("warning","미생성·미지정"),("review","검토")))

    def _build_detail(self):
        card=self.detail_card
        card.columnconfigure(0,weight=1)
        self.day_title=label(card,self.theme,"",font="card",bg=WHITE)
        self.day_title.grid(row=0,column=0,sticky="w",padx=10,pady=(9,3))
        self.contract_label=label(card,self.theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=460)
        self.contract_label.grid(row=1,column=0,sticky="ew",padx=10,pady=(0,4))
        self.day_summary=label(card,self.theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=460)
        self.day_summary.grid(row=2,column=0,sticky="ew",padx=10,pady=(0,4))
        self.day_issues=label(card,self.theme,"",font="small",fg=MUTED,bg=WHITE,wraplength=460)
        self.day_issues.grid(row=3,column=0,sticky="ew",padx=10,pady=(0,4))
        self.table=DataTable(card,COLUMNS,height=6)
        self.table.grid(row=4,column=0,sticky="ew",padx=10,pady=(0,8))
        label(card,self.theme,"선택일 근무 타임라인",font="section",bg=WHITE).grid(row=5,column=0,sticky="w",padx=10,pady=(2,4))
        self.timeline=StaffingTimeline(card,self.theme)
        self.timeline.grid(row=6,column=0,sticky="ew",padx=10,pady=(0,8))
        label(card,self.theme,"조회 월과 겹치는 근로계약",font="section",bg=WHITE).grid(row=7,column=0,sticky="w",padx=10,pady=(2,4))
        self.contract_history=DataTable(card,(TableColumn("period","계약 기간 · 근무 유형",330,160),),height=3)
        self.contract_history.grid(row=8,column=0,sticky="ew",padx=10,pady=(0,8))

    def _render_cells(self):
        self.month_title.configure(text=f"{self.nav.year}년 {self.nav.month}월 개인 근무 일정")
        carry_dates={d.work_date for d in self._snapshot.days
                     if any(s.shift.work_date<d.work_date for s in d.timeline_shifts)} if self._snapshot else set()
        self._cells=individual_cells(self.nav,self._person,self.today(),carry_dates=carry_dates)
        for w,c in zip(self.day_buttons,self._cells):
            w.configure(text=c.text,bg=EMPLOYEE_DAY_COLORS[c.tone],
                        highlightbackground=BLUE if c.selected or c.today else BORDER,
                        highlightthickness=2 if c.selected else 1,
                        state="normal" if self._person is not None and c.number else "disabled")
        self.month_totals.configure(text=month_summary(self._person.statistics) if self._person else "—")

    def _clear(self):
        self._person=None
        super()._clear()
        self.contract_label.configure(text="")
        self.contract_history.set_rows(())
        if self.__dict__.get("identity") is not None:self.identity.configure(text="직원 상세 달력")

    def refresh(self):
        if not self._visible:return False
        self._clear()
        try:
            self.authorize()
            criteria=CalendarQueryCriteria(self.nav.year,self.nav.month,employee_id=self.employee_id)
            result=self.query_loader(criteria)
            person=personal_view(result,self.employee_id,self.nav.year,self.nav.month)
            self.authorize()
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        except WorkScheduleError as exc:
            self._error(str(exc))
            return False
        except Exception:
            self._error("직원 상세 달력을 조회할 수 없습니다. 다시 시도하세요.")
            return False
        if not self._visible:return False
        self._snapshot,self._person=result,person
        self.identity.configure(text=employee_heading(person.employee))
        self.contract_history.set_rows((c.term_id,(contract_text(c),)) for c in person.contracts)
        self.message.configure(text="예정 근무 · 근무 시작일 기준 월간 집계 · 실제 기록은 비교 영역에서 확인",fg=MUTED)
        if self.__dict__.get("comparison") is not None:self.comparison.load(criteria)
        self._render_cells()
        return self._render_selected()

    def _render_selected(self):
        if not self._visible or self._person is None:return False
        try:self.authorize()
        except AuthError:
            self._error("관리자 세션이 종료되었습니다.")
            return False
        item=self._person.days[self.nav.day-1]
        daily=self._snapshot.days[self.nav.day-1]
        s=daily.statistics
        self.day_title.configure(text=f"{item.work_date} · {STATUS_LABELS[item.status]}")
        self.contract_label.configure(text=selected_contract(self._person,item))
        carry=sum(v.shift.work_date<daily.work_date for v in daily.timeline_shifts)
        summary=f"예정 {s.shift_count}건 · 체류 {duration(s.gross_seconds)} / 휴게 {duration(s.break_seconds)} / 순근무 {duration(s.net_seconds)}"
        if carry:summary+=f"\n전일 이월 {carry}건 (선택일 합계 제외)"
        notes = transfer_lines(daily)
        self.day_summary.configure(text=summary+"\n"+split_hours(s)+("\n"+notes if notes else ""))
        self.day_issues.configure(text=day_note(item),fg=DANGER if item.review_reasons or item.missing_normal else MUTED)
        self.table.set_rows(personal_rows(item,daily))
        color_rows(self.table,daily)
        self.timeline.set_day(daily)
        if self.__dict__.get("comparison") is not None:self.comparison.show_day(self.nav.selected_date)
        return True
