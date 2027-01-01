"""v9 per-weekday editor; same validated domain clock parser as uniform schedules."""
import tkinter as tk
from app.gui.components import entry, label
from app.gui.styles import WHITE, MUTED, BLUE, DANGER
from app.models.contract_schedule import WEEKDAYS, clock_label, SCHEDULE_DETAIL_FIELDS
from app.models.employment_term import EmploymentTermInput, EmploymentTermValidationError
from app.models.work_schedule import WeekdayTemplate
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.services.employment_term_policy import normalize_term
from app.gui.components.variable_calendar import friendly_duration

CLOCK_KEYS = SCHEDULE_DETAIL_FIELDS[1:]


def collect_templates(mask, rows):
    result = []
    for i in range(7):
        if mask & (1 << i):
            try:
                v = parse_fixed_schedule(1, *rows[i])
            except EmploymentTermValidationError as exc:
                raise EmploymentTermValidationError("weekday_templates", f"{WEEKDAYS[i]}요일: {exc}") from None
            result.append(WeekdayTemplate(i, *(v[k] for k in CLOCK_KEYS)))
    if not result:
        raise EmploymentTermValidationError("weekday_templates", "정상 근무 요일을 선택하세요.")
    totals = dict(weekly_contract_days=len(result),
                  weekly_contract_seconds=sum(t.net_seconds for t in result))
    # Reuse full domain validation, including weekly total and Sun->Mon overlaps.
    normalized = normalize_term(EmploymentTermInput(
        "2027-01-01", None, 1, "FIXED", conditions_confirmed=1,
        weekday_templates=tuple(result), **totals))
    return normalized.weekday_templates


def template_clocks(t):
    return tuple(clock_label(getattr(t,k), annotate=False) for k in CLOCK_KEYS)


class WeeklyScheduleEditor(tk.Frame):
    def __init__(self, parent, theme, *, weekday_vars, original=()):
        super().__init__(parent, bg=WHITE)
        self.weekdays = weekday_vars
        self.rows, self.inputs, self.summaries = [], [], []
        self._traces = []
        self._seeded = set()
        self._enabled = False
        saved = {t.weekday: t for t in original}
        for col,title in enumerate(("요일","출근","퇴근","휴게 시작","휴게 종료","일 순근로시간")):
            self.columnconfigure(col,weight=1 if 1<=col<=4 else 0)
            label(self,theme,title,font="small",fg=MUTED,bg=WHITE).grid(row=0,column=col,padx=3,pady=4,sticky="w")
        for i,day in enumerate(WEEKDAYS):
            label(self,theme,day,bg=WHITE).grid(row=i+1,column=0,padx=4,sticky="w")
            values=template_clocks(saved[i]) if i in saved else ("",)*4
            if i in saved: self._seeded.add(i)
            variables=[tk.StringVar(self,value=v) for v in values]
            self.rows.append(variables)
            widgets=[]
            for col,var in enumerate(variables,1):
                w=entry(self,theme,textvariable=var,width=6)
                w.grid(row=i+1,column=col,padx=3,pady=3,sticky="ew")
                widgets.append(w)
                self._traces.append((var,var.trace_add("write",self.refresh)))
            self.inputs.append(widgets)
            summary=label(self,theme,"—",bg=WHITE,font="small")
            summary.grid(row=i+1,column=5,padx=4,sticky="w")
            self.summaries.append(summary)
        self.total=label(self,theme,"",font="section",fg=BLUE,bg=WHITE)
        self.total.grid(row=8,column=0,columnspan=6,sticky="w",padx=4,pady=(8,2))
        self.error=label(self,theme,"",fg=DANGER,bg=WHITE,font="small",wraplength=500)
        self.error.grid(row=9,column=0,columnspan=6,sticky="ew",padx=4,pady=3)

    def sync(self, enabled, common):
        self._enabled=enabled
        if enabled:
            # Seed only previously untouched days; switching modes never erases drafts.
            for i,var in enumerate(self.weekdays):
                if var.get() and i not in self._seeded:
                    self._seeded.add(i)
                    for field,value in zip(self.rows[i],common):
                        field.set(value)
        self.refresh()

    def collect(self):
        mask=sum(1<<i for i,var in enumerate(self.weekdays) if var.get())
        return collect_templates(mask,[tuple(v.get() for v in row) for row in self.rows])

    def refresh(self,*_):
        if not hasattr(self,"total"):
            return
        for i,(widgets,summary) in enumerate(zip(self.inputs,self.summaries)):
            active=self._enabled and self.weekdays[i].get()
            for w in widgets:
                w.state(["!disabled" if active else "disabled"])
            text="—"
            if active:
                try:
                    parsed=parse_fixed_schedule(1,*(v.get() for v in self.rows[i]))
                    text=friendly_duration(parsed["weekly_contract_seconds"])
                    if parsed["work_end_minute"]>=1440:
                        text+=" · 익일 퇴근"
                except EmploymentTermValidationError:
                    text="입력 확인"
            summary.configure(text=text)
        if not self._enabled:
            return
        try:
            templates=self.collect()
        except EmploymentTermValidationError as exc:
            self.total.configure(text="주 순근로시간 —")
            self.error.configure(text=str(exc))
        else:
            self.total.configure(text=f"주 {len(templates)}일 · 순근로 {friendly_duration(sum(t.net_seconds for t in templates))}")
            self.error.configure(text="")

    def destroy(self):
        for var,trace in self._traces:
            var.trace_remove("write",trace)
        self._traces.clear()
        super().destroy()
