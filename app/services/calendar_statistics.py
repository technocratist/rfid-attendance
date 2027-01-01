"""Effective intervals, scheduled totals and civil-day staffing counts."""
from collections import defaultdict
from app.infrastructure.system_clock import local_datetime
from app.models.calendar_query import (
    CalendarDayStatus, CalendarQueryUnavailable, CalendarShift, CalendarStatistics,
    TimeSegment, TimelineBand, TimelineShift,
)


def clip(segments, start, end):
    return tuple(TimeSegment(max(s.start_at,start), min(s.end_at,end))
                 for s in segments if max(s.start_at,start)<min(s.end_at,end))


def subtract(segments, cut_start, cut_end):
    result=[]
    for s in segments:
        if s.end_at <= cut_start or s.start_at >= cut_end:
            result.append(s)
        else:
            if s.start_at < cut_start:
                result.append(TimeSegment(s.start_at,cut_start))
            if cut_end < s.end_at:
                result.append(TimeSegment(cut_end,s.end_at))
    return tuple(result)


def shift_views(rows, links, cancelled=frozenset()):
    originals, replacements = defaultdict(list), {}
    for link in links:
        originals[link.original_id].append(link)
        if link.replacement_id in replacements:
            raise CalendarQueryUnavailable("중복 대타 연결을 확인하세요.")
        replacements[link.replacement_id] = link
    result=[]
    for row in rows:
        duration = row.end_at-row.start_at
        if (duration <= 0 or duration > 86400 or not 0 <= row.planned_break_seconds <= duration
                or (row.break_start_at is None)!=(row.break_end_at is None)):
            raise CalendarQueryUnavailable("근무 일정 시간 데이터의 무결성을 확인하세요.")
        if row.break_start_at is not None and (
            not row.start_at <= row.break_start_at < row.break_end_at <= row.end_at
            or row.break_end_at-row.break_start_at!=row.planned_break_seconds
        ):
            raise CalendarQueryUnavailable("휴게 구간의 무결성을 확인하세요.")
        try:
            if local_datetime(row.start_at).date().isoformat()!=row.work_date:
                raise ValueError
            local_datetime(row.end_at)
        except (ValueError,OverflowError,OSError):
            raise CalendarQueryUnavailable("근무일 및 KST 시각의 무결성을 확인하세요.") from None
        kind = "SUBSTITUTE" if row.schedule_id in replacements else ("NORMAL" if row.schedule_kind=="CONTRACTED" else "EXTRA")
        old_links=originals[row.schedule_id]
        linked=tuple(sorted([l.substitution_id for l in old_links]+
                            ([replacements[row.schedule_id].substitution_id] if kind=="SUBSTITUTE" else [])))
        segments=(TimeSegment(row.start_at,row.end_at),) if row.status=="PLANNED" else ()
        for l in old_links:
            if not row.start_at<=l.start_at<l.end_at<=row.end_at:
                raise CalendarQueryUnavailable("대타 시간 구간의 무결성을 확인하세요.")
            segments=subtract(segments,l.start_at,l.end_at)
        breaks=()
        if row.break_start_at is not None:
            breaks=tuple(b for s in segments for b in clip((TimeSegment(row.break_start_at,row.break_end_at),),
                                                            s.start_at,s.end_at))
            break_seconds=sum(b.seconds for b in breaks)
        elif not segments or row.planned_break_seconds==0:
            break_seconds=0
        elif sum(s.seconds for s in segments)==duration:
            break_seconds=row.planned_break_seconds
        else:
            # Legacy duration-only break cannot be allocated to a partly transferred shift.
            break_seconds=None
        related = [replacements[row.schedule_id]] if kind=="SUBSTITUTE" else old_links
        if row.status=="CANCELLED" and row.schedule_id in cancelled:
            kind = "SUBSTITUTE"
        transfers = tuple(l.transfer for l in sorted(related,key=lambda x:x.start_at) if l.transfer)
        result.append(CalendarShift(row.schedule_id,row.employee_id,row.work_date,row.start_at,row.end_at,
            row.planned_break_seconds,row.break_start_at,row.break_end_at,row.contracted_seconds,row.term_id,
            row.source,row.status,kind,row.revision,linked,segments,breaks,break_seconds,transfers))
    # Fail closed on corrupted overlapping effective rows rather than summing duplicate hours.
    by_employee=defaultdict(list)
    for s in result:
        by_employee[s.employee_id].extend(s.segments)
    for segments in by_employee.values():
        ordered=sorted(segments,key=lambda x:(x.start_at,x.end_at))
        if any(a.end_at>b.start_at for a,b in zip(ordered,ordered[1:])):
            raise CalendarQueryUnavailable("겹치는 근무 일정이 있습니다. 관리자 검토가 필요합니다.")
    return tuple(result)


def statistics(entries):
    """Entries are (employee_id, EmployeeCalendarDay); only work_date accounting."""
    rows=tuple(entries)
    active=tuple(s for _,d in rows for s in d.shifts if s.segments)
    unknown=sum(s.effective_break_seconds is None for s in active)
    gross=sum(s.gross_seconds for s in active)
    breaks=None if unknown else sum(s.effective_break_seconds for s in active)
    def net(kind):
        values = [s.net_seconds for s in active if s.kind == kind]
        return None if None in values else sum(values)

    return CalendarStatistics(
        normal_net_seconds=net("NORMAL"), extra_net_seconds=net("EXTRA"),
        substitute_net_seconds=net("SUBSTITUTE"),
        employee_count=len({s.employee_id for s in active}),
        work_day_count=len({(e,d.work_date) for e,d in rows if d.has_work}),
        calendar_work_day_count=len({d.work_date for _,d in rows if d.has_work}),
        shift_count=len(active),
        normal_shift_count=sum(s.kind=="NORMAL" for s in active),
        extra_shift_count=sum(s.kind=="EXTRA" for s in active),
        substitute_shift_count=sum(s.kind=="SUBSTITUTE" for s in active),
        normal_employee_count=len({s.employee_id for s in active if s.kind=="NORMAL"}),
        extra_employee_count=len({s.employee_id for s in active if s.kind=="EXTRA"}),
        substitute_employee_count=len({s.employee_id for s in active if s.kind=="SUBSTITUTE"}),
        gross_seconds=gross,break_seconds=breaks,net_seconds=None if unknown else gross-breaks,
        missing_count=sum(d.missing_normal for _,d in rows),
        cancelled_shift_count=sum(s.status=="CANCELLED" for _,d in rows for s in d.shifts),
        review_day_count=sum(d.status==CalendarDayStatus.REVIEW for _,d in rows),
        unspecified_day_count=sum(d.status==CalendarDayStatus.UNSPECIFIED for _,d in rows),
        unknown_break_shift_count=unknown,
    )


def timeline(shifts, employee_map, start, end):
    """Exact interval boundaries, unique employee counts, including carry-in.
    For breaks known only by duration, expose min/max rather than inventing clocks.
    """
    views=[]
    events=defaultdict(list)
    for s in shifts:
        segments=clip(s.segments,start,end)
        if not segments:
            continue
        breaks=clip(s.breaks,start,end)
        views.append(TimelineShift(employee_map[s.employee_id],s,segments,breaks))
        for seg in segments:
            events[seg.start_at].append((s.employee_id,s.kind,1,"shift"))
            events[seg.end_at].append((s.employee_id,s.kind,-1,"shift"))
            if s.planned_break_seconds and s.break_start_at is None:
                events[seg.start_at].append((s.employee_id,s.kind,1,"uncertain"))
                events[seg.end_at].append((s.employee_id,s.kind,-1,"uncertain"))
        for b in breaks:
            events[b.start_at].append((s.employee_id,s.kind,1,"break"))
            events[b.end_at].append((s.employee_id,s.kind,-1,"break"))
    events[start]; events[end]
    counts={k:defaultdict(int) for k in ("shift","break","uncertain","substitute")}
    boundaries=sorted(events)
    bands=[]
    for a,b in zip(boundaries,boundaries[1:]):
        for employee,kind,delta,bucket in events[a]:
            counts[bucket][employee]+=delta
            if bucket=="shift" and kind=="SUBSTITUTE":
                counts["substitute"][employee]+=delta
        scheduled={e for e,n in counts["shift"].items() if n>0}
        known={e for e in scheduled if counts["break"][e]==0}
        minimum={e for e in known if counts["uncertain"][e]==0}
        current=TimelineBand(a,b,len(scheduled),len(minimum),len(known),
                             sum(counts["substitute"][e]>0 for e in scheduled))
        if bands and (bands[-1].scheduled_count,bands[-1].on_duty_min_count,bands[-1].on_duty_max_count,bands[-1].substitute_count)==(
                current.scheduled_count,current.on_duty_min_count,current.on_duty_max_count,current.substitute_count):
            prev=bands[-1]
            bands[-1]=TimelineBand(prev.start_at,b,*(
                prev.scheduled_count,prev.on_duty_min_count,prev.on_duty_max_count,prev.substitute_count))
        else:
            bands.append(current)
    return tuple(sorted(views,key=lambda v:(v.segments[0].start_at,v.employee.employee_code,v.shift.schedule_id))),tuple(bands)
