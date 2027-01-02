"""Presentation rules shared by both schedule calendars and the employee roster."""
from datetime import date
from app.gui.schedule_calendar_policy import KIND_LABELS, clock, duration, ranges
from app.models.schedule_comparison import ScheduleReviewFlag as F

FLAGS = {
    F.TOLERATED:"허용 범위 내 정상",
    F.ALLOCATION_REQUIRED:"시간 배분 필요", F.CLOCK_UNTRUSTED:"시각 확인",
    F.MISSING_CHECK_IN:"출근 누락 의심", F.MISSING_CHECK_OUT:"퇴근 누락 의심",
    F.LATE_SUSPECTED:"지각 의심", F.EARLY_LEAVE_SUSPECTED:"조퇴 의심",
    F.OVERTIME_SUSPECTED:"초과근무 의심", F.UNSCHEDULED:"예정 외 근무",
    F.BREAK_MISMATCH:"휴게 차이", F.BREAK_UNCONFIRMED:"휴게 미확정",
    F.IN_PROGRESS:"근무 중", F.UPCOMING:"근무 예정", F.MATCHED:"예정 일치",
    F.EXCLUDED:"비교 제외", F.REVIEW_REQUIRED:"검토 필요",
}


def flag_text(row):
    return " · ".join(title for key,title in FLAGS.items() if key in row.flags and
                      (key != F.REVIEW_REQUIRED or len(row.flags)==1))


def signed(value):
    if value is None:
        return "—"
    return ("+" if value>0 else "−" if value<0 else "") + duration(abs(value))


def actual_range(record, day):
    try:
        end = clock(record.check_out_at,day) if record.check_out_at is not None else "미퇴근"
        return clock(record.check_in_at,day)+"~"+end
    except (ValueError, OverflowError, OSError):
        return "시각 확인"


def day_rows(view,day):
    people = {s.employee.employee_id:s.employee for s in view.statistics}
    for row in view.rows:
        days = {s.work_date for s in row.schedules} or {row.work_date}
        if day.isoformat() not in days:
            continue
        person = people[row.employee_id]
        plans = " / ".join(KIND_LABELS[p.kind]+" "+ranges(p.segments,day)
                           for p in row.schedules)
        actual = " / ".join(actual_range(r,day) for r in row.records)
        yield row,(f"{person.name} ({person.employee_code})",flag_text(row),plans or "—",actual or "—",
                   signed(row.start_delta),signed(row.end_delta),signed(row.net_delta))


def measures(row):
    day = date.fromisoformat(row.work_date)
    p = row.schedules[0] if len(row.schedules)==1 else None
    r = row.records[0] if len(row.records)==1 else None
    span = p.segments[0] if p and len(p.segments)==1 else None
    def fmt(v):
        return "미확정" if v is None else duration(v)
    actual = actual_range(r,day).split("~") if r else []
    times = actual if len(actual)==2 else ["—","—"]
    yield "출근",clock(span.start_at,day) if span else "—",times[0],signed(row.start_delta)
    yield "퇴근",clock(span.end_at,day) if span else "—",times[1],signed(row.end_delta)
    for title,attr,delta in (("체류","gross",row.gross_delta),("휴게","break",row.break_delta),
                             ("순근무","net",row.net_delta)):
        planned = ("effective_" if attr=="break" else "")+attr+"_seconds"
        yield (title,fmt(getattr(p,planned)) if p and p.segments else "—",
               fmt(getattr(r,attr+"_seconds")) if r else "—",signed(delta))


FIELDS = ("employee_code","name","workplace","normal_days","has_substitution","count","days",
          "planned_seconds","actual_seconds","comparable_seconds","upcoming_count","pending_count","review_count")


def roster_value(s,key):
    if key in ("employee_code","name"):
        return getattr(s.employee,key)
    if key=="workplace":
        from app.models.employee import WORKPLACES
        return WORKPLACES.get(s.employee.workplace_code,"미지정")
    return getattr(s,key)


def roster_values(s):
    for key in FIELDS:
        value=roster_value(s,key)
        if key.endswith("_seconds"):
            yield duration(value) if value is not None else "미확정"
        elif key=="has_substitution":
            yield "있음" if value else "없음"
        else:
            yield str(value)


def roster_page(items,key,descending,page,size=30):
    if key not in FIELDS:
        raise ValueError(key)
    known,unknown=[],[]
    for s in items:
        (unknown if roster_value(s,key) is None else known).append(s)
    known.sort(key=lambda s:roster_value(s,key),reverse=descending)
    pages=max(1,(len(items)+size-1)//size)
    page=max(0,min(page,pages-1))
    return (known+unknown)[page*size:(page+1)*size],page,pages
