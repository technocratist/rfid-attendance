"""Read-only employee calendar projections; never invent a schedule or a break."""
from datetime import date, timedelta
from app.gui.schedule_calendar_policy import (
    CellView, DAY_COLORS, STATUS_LABELS, KIND_LABELS, clock, ranges, duration,
    _break_text, split_hours,
)
from app.models.calendar_query import BranchCalendarView, CalendarDayStatus as S, CalendarQueryValidationError
from app.models.employee import WORKPLACES
from app.services.calendar_dates import month_cells

EMPLOYEE_DAY_COLORS={**DAY_COLORS,"normal":"#E5F4EC","extra":"#F1E7F8",
    "substitute":"#DFEAFA","off":"#EDF0F4","cancelled":"#F4E9E0","outside":"#F8F9FA"}
STATUS_TONES={S.OUTSIDE_EMPLOYMENT:"outside",S.OUTSIDE_CONTRACT:"outside",
    S.DESIGNATED_OFF:"off",S.REGULAR_OFF:"off",S.CANCELLED:"cancelled",
    S.SUBSTITUTED:"cancelled",S.MISSING:"warning",S.UNSPECIFIED:"warning",S.REVIEW:"review"}
REASONS={"OVERLAPPING_CONTRACTS":"계약 기간 중복","INVALID_CONTRACT":"계약 조건 오류",
    "SCHEDULE_OUTSIDE_EMPLOYMENT":"재직 기간 외 일정","NORMAL_WITHOUT_CONTRACT":"계약 없는 정상 일정",
    "SCHEDULE_CONTRACT_MISMATCH":"일정과 적용 계약 불일치","OFF_WITH_NORMAL_SCHEDULE":"휴무일에 정상 일정 존재"}
TYPES={"FIXED":"고정근무","VARIABLE":"변동근무"}
EMPLOYMENT={"ACTIVE":"재직","INACTIVE":"휴직","RESIGNED":"퇴직"}


def personal_view(snapshot, employee_id, year, month):
    """Fail closed before showing any records if a loader returns wrong scope."""
    if (not isinstance(snapshot,BranchCalendarView) or (snapshot.year,snapshot.month)!=(year,month)
            or snapshot.firstweekday!=6 or len(snapshot.employees)!=1
            or snapshot.employees[0].employee.employee_id!=employee_id):
        raise CalendarQueryValidationError("직원 달력 조회 범위가 일치하지 않습니다.")
    person=snapshot.employees[0]
    expected=tuple(date(year,month,n).isoformat() for n in month_cells(year,month) if n)
    if (tuple(d.work_date for d in person.days)!=expected or tuple(d.work_date for d in snapshot.days)!=expected
            or any(len(d.employees)!=1 or d.employees[0].employee.employee_id!=employee_id
                   or any(v.employee.employee_id!=employee_id or v.shift.employee_id!=employee_id for v in d.timeline_shifts)
                   for d in snapshot.days)
            or any(s.employee_id!=employee_id for d in person.days for s in d.shifts)):
        raise CalendarQueryValidationError("직원 달력 조회 범위가 일치하지 않습니다.")
    return person


def employee_heading(person):
    return (f"{person.name} ({person.employee_code}) · {person.position or '직책 미지정'} · "
            f"{WORKPLACES.get(person.workplace_code,'소속 미지정')} · {EMPLOYMENT.get(person.status,person.status)}")


def contract_text(contract):
    last=(date.fromisoformat(contract.effective_to)-timedelta(days=1)).isoformat() if contract.effective_to else "기간의 정함 없음"
    return (f"{contract.effective_from} ~ {last} · {TYPES.get(contract.schedule_type,'미확정')}"
            +("" if contract.conditions_confirmed else " · 근로조건 미확정"))


def selected_contract(person, day):
    return next((contract_text(c) for c in person.contracts if c.term_id==day.contract_id),
                "해당 날짜 적용 계약 없음")


def active_shifts(day):
    return tuple(s for s in day.shifts if s.segments)


def individual_cells(nav, person, today, *, carry_dates=frozenset()):
    by_day={date.fromisoformat(d.work_date).day:d for d in person.days} if person else {}
    cells=[]
    for n in month_cells(nav.year,nav.month):
        if not n:
            cells.append(CellView(0,"","empty",False,False));continue
        current=date(nav.year,nav.month,n)
        heading=str(n)+(" · 오늘" if current==today else "")
        item=by_day.get(n)
        text=heading+"\n—"
        tone="empty"
        if item:
            shifts=active_shifts(item)
            status=STATUS_LABELS[item.status]
            covered = [s for s in item.shifts if s.kind=="NORMAL" and s.transfers]
            if shifts:
                first=shifts[0]
                seg=first.segments[0]
                a,b=clock(seg.start_at,current),clock(seg.end_at,current)
                # Only the first effective interval fits the cell; all intervals in detail.
                count=sum(len(s.segments) for s in shifts)
                kinds="/".join(KIND_LABELS[k] for k in KIND_LABELS if any(s.kind==k for s in shifts))
                status=kinds if item.status==S.WORK else status
                if covered and item.status!=S.REVIEW:
                    status = ("부분 대체" if any(s.segments for s in covered) else "전체 대체") + (
                              "·대타" if any(s.kind=="SUBSTITUTE" for s in shifts) else "")
                detail=f"{a}~{b}"
                if count>1:detail+=f" +{count-1}"
                text=f"{heading}\n{status}\n{detail}"
                if item.missing_normal:text+="\n정상 미생성"
                tone=("substitute" if any(s.kind=="SUBSTITUTE" for s in shifts) else
                      "extra" if all(s.kind=="EXTRA" for s in shifts) else "normal")
                if item.status==S.REVIEW:tone="review"
                elif item.missing_normal:tone="warning"
            else:
                if item.status==S.SUBSTITUTED:
                    status="전체 대체"
                text=f"{heading}\n{status}"
                tone=STATUS_TONES.get(item.status,"empty")
                if item.expected and item.missing_normal:
                    text+="\n"+clock(item.expected.start_at,current)+"~"+clock(item.expected.end_at,current)
        if current.isoformat() in carry_dates:
            text+="\n전일 이월"
        cells.append(CellView(n,text,tone,n==nav.day,current==today))
    return tuple(cells)


def month_summary(s):
    return (f"예정 근무일 {s.work_day_count}일 · 일정 {s.shift_count}건\n"
            f"체류 {duration(s.gross_seconds)} / 휴게 {duration(s.break_seconds)} / 순근무 {duration(s.net_seconds)}\n"
            f"정상 {s.normal_shift_count} · 추가 {s.extra_shift_count} · 대타 {s.substitute_shift_count}건\n"
            f"{split_hours(s)}\n"
            f"취소 {s.cancelled_shift_count} · 미생성 {s.missing_count} · 검토 {s.review_day_count} · 미지정 {s.unspecified_day_count}건"
            +(f" · 휴게 검토 {s.unknown_break_shift_count}건" if s.unknown_break_shift_count else ""))


def day_note(item):
    parts=[]
    if item.day_type:
        parts.append({"OFF":"지정 휴무","WEEKLY_REST":"주휴일 지정","HOLIDAY":"휴일 지정","WORK":"근무일 지정"}.get(item.day_type,item.day_type))
    if item.missing_normal:parts.append("계약상 정상 일정 미생성 (근무시간 집계 제외)")
    parts.extend(REASONS.get(r,r) for r in item.review_reasons)
    if item.expected:
        d=date.fromisoformat(item.work_date)
        e=item.expected
        rest=(f"{clock(e.break_start_at,d)}~{clock(e.break_end_at,d)}" if e.break_start_at is not None
              else duration(e.planned_break_seconds))
        parts.append(f"계약상 예정 {clock(e.start_at,d)}~{clock(e.end_at,d)} · 휴게 {rest}")
    return "\n".join(parts) or "—"


def personal_rows(item, daily):
    """Show every same-work-date row incl cancelled/replaced, then clipped carry-in."""
    d=date.fromisoformat(item.work_date)
    output=[]
    for shift in item.shifts:
        kind=KIND_LABELS[shift.kind]
        if shift.segments:
            if shift.substitution_ids and shift.kind=="NORMAL":kind+=" · 부분 대체"
            values=(kind,ranges(shift.segments,d),_break_text(shift,shift.breaks,shift.effective_break_seconds,d),
                    duration(shift.gross_seconds),duration(shift.net_seconds),"예정")
        else:
            status="취소" if shift.status=="CANCELLED" else "대타 대체" if shift.substitution_ids else "제외"
            values=(kind,f"{clock(shift.start_at,d)}~{clock(shift.end_at,d)}",
                    duration(shift.planned_break_seconds),"—","—",status+" (집계 제외)")
        output.append(("shift:"+shift.schedule_id,values))
    for view in daily.timeline_shifts:
        s=view.shift
        if s.work_date>=item.work_date:continue
        gross=sum(seg.seconds for seg in view.segments)
        rest=sum(seg.seconds for seg in view.breaks) if s.break_start_at is not None else (
            0 if not s.planned_break_seconds else s.effective_break_seconds if gross==s.gross_seconds else None)
        output.append(("carry:"+s.schedule_id,("전일 이월 · "+KIND_LABELS[s.kind],
            ranges(view.segments,d),_break_text(s,view.breaks,rest,d),duration(gross),
            duration(None if rest is None else gross-rest),"시작일 집계")))
    return tuple(output)


def employee_for_row(daily, iid):
    """Resolve the actual row ID from the selected day, never the displayed name."""
    for item in daily.employees:
        if iid=="issue:"+item.employee.employee_id and (item.day.missing_normal or item.day.status==S.REVIEW):
            return item.employee.employee_id
        if any(iid=="shift:"+s.schedule_id and s.segments for s in item.day.shifts):
            return item.employee.employee_id
    for view in daily.timeline_shifts:
        if iid=="shift:"+view.shift.schedule_id:
            return view.employee.employee_id
    return None
