"""Pure presentation/state helpers for the read-only branch calendar."""
from dataclasses import dataclass
from datetime import date
from app.infrastructure.system_clock import local_datetime
from app.models.calendar_query import CalendarDayStatus as S, CalendarQueryCriteria, CalendarQueryValidationError
from app.models.employee import WORKPLACES, EMPLOYEE_POSITIONS
from app.services.calendar_dates import month_bounds, month_cells

WORKPLACE_LABELS = {"전체 소속":None, **{name:code for code,name in WORKPLACES.items()}, "미지정":""}
POSITION_LABELS = {"전체 직책":None, **{p:p for p in EMPLOYEE_POSITIONS}}
KIND_LABELS = {"NORMAL":"정상", "EXTRA":"추가", "SUBSTITUTE":"대타"}
KIND_COLORS = {"NORMAL":"#26805A", "EXTRA":"#8264A9", "SUBSTITUTE":"#316AC5"}
STATUS_LABELS = {
    S.OUTSIDE_EMPLOYMENT:"재직 기간 외", S.OUTSIDE_CONTRACT:"계약 외",
    S.DESIGNATED_OFF:"지정 휴무", S.WORK:"근무", S.CANCELLED:"취소",
    S.MISSING:"미생성", S.REGULAR_OFF:"정기 휴무", S.UNSPECIFIED:"미지정",
    S.SUBSTITUTED:"대타 대체", S.REVIEW:"검토 필요",
}
DAY_COLORS = {"work":"#E5F4EC", "empty":"#F4F6F9", "warning":"#FFF2D1",
              "review":"#FCE5E7", "selected":"#DCEAFF"}


@dataclass
class CalendarNavigation:
    year: int
    month: int
    day: int

    @classmethod
    def at(cls, today):
        return cls(today.year,today.month,today.day)

    def select_month(self, year, month):
        first,last=month_bounds(year,month)  # validate before mutating
        self.year,self.month=first.year,first.month
        self.day=min(max(self.day,1),last.day)

    def move(self, offset):
        if type(offset) is not int:
            raise CalendarQueryValidationError("이동할 월을 확인하세요.")
        year,month=divmod(self.year*12+self.month-1+offset,12)
        self.select_month(year,month+1)

    def today(self, current):
        self.select_month(current.year,current.month)
        self.day=current.day

    def select_day(self, day):
        _,last=month_bounds(self.year,self.month)
        if type(day) is not int or not 1<=day<=last.day:
            raise CalendarQueryValidationError("선택 날짜를 확인하세요.")
        self.day=day

    @property
    def selected_date(self):
        return date(self.year,self.month,self.day)

    def criteria(self, workplace_label, position_label, keyword):
        if workplace_label not in WORKPLACE_LABELS or position_label not in POSITION_LABELS:
            raise CalendarQueryValidationError("조회 조건을 확인하세요.")
        if not isinstance(keyword,str) or len(keyword.strip())>100 or "\x00" in keyword:
            raise CalendarQueryValidationError("검색어는 100자 이내로 입력하세요.")
        return CalendarQueryCriteria(self.year,self.month,workplace_code=WORKPLACE_LABELS[workplace_label],
                                     keyword=keyword.strip(),position=POSITION_LABELS[position_label])


def parse_month(year, month):
    if not isinstance(year,str) or not year.isascii() or not year.isdecimal() or len(year)!=4:
        raise CalendarQueryValidationError("연도는 네 자리 숫자로 입력하세요.")
    if not isinstance(month,str) or not month.isascii() or not month.isdecimal() or len(month)>2:
        raise CalendarQueryValidationError("월은 1~12로 선택하세요.")
    first,_=month_bounds(int(year),int(month))
    return first.year,first.month


def duration(seconds):
    if seconds is None:
        return "확인 필요"
    h,r=divmod(seconds,3600)
    m,s=divmod(r,60)
    return f"{h}:{m:02d}" if not s else f"{h}:{m:02d}:{s:02d}"


def clock(epoch, day):
    if epoch is None:
        return "—"
    value=local_datetime(epoch)
    offset=(value.date()-day).days
    prefix={-1:"전일 ",0:"",1:"익일 "}.get(offset,f"{offset:+d}일 ")
    return prefix+value.strftime("%H:%M:%S" if value.second else "%H:%M")


def ranges(segments, day):
    return " / ".join(f"{clock(s.start_at,day)}~{clock(s.end_at,day)}" for s in segments) or "—"


def counts_text(stats):
    return f"정상 {stats.normal_employee_count}명 · 추가 {stats.extra_employee_count}명 · 대타 {stats.substitute_employee_count}명"


def issue_text(stats):
    values=[]
    for title,count in (("미생성",stats.missing_count),("검토",stats.review_day_count),
                        ("미지정",stats.unspecified_day_count)):
        if count:values.append(f"{title} {count}")
    return " · ".join(values)


@dataclass(frozen=True)
class CellView:
    number: int
    text: str
    tone: str
    selected: bool
    today: bool


def cell_views(nav, snapshot, today):
    by_day={date.fromisoformat(d.work_date).day:d for d in snapshot.days} if snapshot else {}
    result=[]
    for number in month_cells(nav.year,nav.month):
        if not number:
            result.append(CellView(0,"","empty",False,False))
            continue
        current=date(nav.year,nav.month,number)
        heading=str(number)+(" · 오늘" if current==today else "")
        view=by_day.get(number)
        if view is None:
            text=heading+"\n—"
            tone="empty"
        else:
            s=view.statistics
            counts=f"정{s.normal_employee_count}·대{s.substitute_employee_count}"
            if s.review_day_count:
                warning=f"검토 {s.review_day_count}"
                tone="review"
            elif s.missing_count:
                warning=f"미생성 {s.missing_count}"
                tone="warning"
            else:
                warning=f"미지정 {s.unspecified_day_count}" if s.unspecified_day_count else ""
                tone="work" if s.employee_count else "empty"
            text=f"{heading}\n{s.employee_count}명\n{counts}"
            if warning:text+="\n"+warning
        result.append(CellView(number,text,tone,number==nav.day,current==today))
    return tuple(result)


def _break_text(shift, breaks, seconds, day):
    if seconds is None:
        return "확인 필요"
    if breaks:
        return ranges(breaks,day)
    if seconds==0:
        return "없음"
    return f"{duration(seconds)} (구간 미상)"


def _row(employee, shift, day, segments, breaks, break_seconds, *, carry=False, review=False):
    gross=sum(s.seconds for s in segments)
    net=None if break_seconds is None else gross-break_seconds
    kind=KIND_LABELS[shift.kind]
    if carry:kind="전일 이월 · "+kind
    if review:kind+=" · 검토"
    workplace=WORKPLACES.get(employee.workplace_code,"미지정")
    return (f"shift:{shift.schedule_id}",(
        employee.name,employee.employee_code,employee.position or "—",workplace,kind,
        ranges(segments,day),_break_text(shift,breaks,break_seconds,day),duration(net)))


def daily_rows(daily, *, include_issues=False):
    """Rows for selected start date plus previous-day spill-in (clipped).
    All effective shift IDs are unique, even when an employee works twice.
    """
    day=date.fromisoformat(daily.work_date)
    rows=[]
    for item in daily.employees:
        for shift in item.day.shifts:
            if not shift.segments:continue
            rows.append((shift.start_at,item.employee.employee_code,
                         _row(item.employee,shift,day,shift.segments,shift.breaks,
                              shift.effective_break_seconds,review=item.day.status==S.REVIEW)))
        if include_issues and (item.day.missing_normal or item.day.status==S.REVIEW):
            reason="미생성" if item.day.missing_normal else "검토 필요"
            expected=item.day.expected
            when=(f"{clock(expected.start_at,day)}~{clock(expected.end_at,day)} (계약)" if expected else "—")
            rows.append((2**63-1,item.employee.employee_code,
                (f"issue:{item.employee.employee_id}",(item.employee.name,item.employee.employee_code,
                    item.employee.position or "—",WORKPLACES.get(item.employee.workplace_code,"미지정"),
                    reason,when,"—","—"))))
    for view in daily.timeline_shifts:
        shift=view.shift
        if shift.work_date>=daily.work_date:continue
        gross=sum(s.seconds for s in view.segments)
        if shift.break_start_at is not None:
            seconds=sum(s.seconds for s in view.breaks)
        elif shift.planned_break_seconds==0:
            seconds=0
        elif gross==shift.gross_seconds:
            seconds=shift.effective_break_seconds
        else:
            seconds=None
        rows.append((view.segments[0].start_at,view.employee.employee_code,
                     _row(view.employee,shift,day,view.segments,view.breaks,seconds,carry=True)))
    return tuple(r for _,_,r in sorted(rows,key=lambda x:(x[0],x[1],x[2][0])))


def carry_count(daily):
    return len({s.employee.employee_id for s in daily.timeline_shifts if s.shift.work_date<daily.work_date})
