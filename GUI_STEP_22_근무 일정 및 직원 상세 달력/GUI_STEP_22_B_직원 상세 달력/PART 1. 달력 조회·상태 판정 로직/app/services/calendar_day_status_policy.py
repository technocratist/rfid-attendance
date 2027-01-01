"""Planned-day classification. Never equates missing RFID with absence."""
from app.models.calendar_query import CalendarDayStatus as S, EmployeeCalendarDay, ExpectedShift
from app.models.work_schedule import WorkScheduleError
from app.models.employment_term import EmploymentTermValidationError
from app.services.schedule_generation_policy import schedule_on


def classify_day(employee, day, terms, shifts, day_type=None, invalid_terms=frozenset()):
    key = day.isoformat()
    employed = employee.hired_on <= key and (employee.resigned_on is None or key <= employee.resigned_on)
    matches = tuple(t for t in terms if t.effective_from <= key and (t.effective_to is None or key < t.effective_to))
    term = matches[0] if len(matches) == 1 else None
    term_id = term.term_id if term and employed else None
    active = tuple(s for s in shifts if s.segments)
    normal = any(s.kind == "NORMAL" for s in active)
    raw_normal = tuple(s for s in shifts if s.kind == "NORMAL" and s.status == "PLANNED")
    transferred = any(not s.segments and s.substitution_ids for s in raw_normal)
    cancelled = tuple(s for s in shifts if s.status == "CANCELLED")
    off = day_type in ("OFF", "WEEKLY_REST", "HOLIDAY")
    reasons = []
    expected = None
    known = False
    if employed and len(matches) > 1:
        reasons.append("OVERLAPPING_CONTRACTS")
    elif employed and term:
        if term.term_id in invalid_terms:
            reasons.append("INVALID_CONTRACT")
        elif term.conditions_confirmed:
            known = term.schedule_type == "FIXED" and bool(term.effective_weekday_templates)
            try:
                data = schedule_on(term, employee, day)
                if data:
                    expected = ExpectedShift(data.start_at,data.end_at,data.break_start_at,
                                             data.break_end_at,data.planned_break_seconds)
            except (WorkScheduleError,EmploymentTermValidationError):
                reasons.append("INVALID_CONTRACT")
    if active and not employed:
        reasons.append("SCHEDULE_OUTSIDE_EMPLOYMENT")
    if normal and not matches:
        reasons.append("NORMAL_WITHOUT_CONTRACT")
    if term and any(s.term_id is not None and s.term_id != term_id for s in raw_normal):
        reasons.append("SCHEDULE_CONTRACT_MISMATCH")
    if day_type == "OFF" and normal:
        reasons.append("OFF_WITH_NORMAL_SCHEDULE")
    # Cancellation of an earlier contract is history, not cancellation of the current expected shift.
    cancelled_normal = any(s.kind == "NORMAL" and s.term_id in (None,term_id) for s in cancelled)
    missing = bool(expected and not off and not normal and not transferred and not cancelled_normal)
    if reasons:
        status = S.REVIEW
    elif not employed:
        status = S.OUTSIDE_EMPLOYMENT
    elif active:
        status = S.WORK
    elif off:
        status = S.DESIGNATED_OFF
    elif transferred:
        status = S.SUBSTITUTED
    elif missing:
        status = S.MISSING
    elif cancelled:
        status = S.CANCELLED
    elif not term:
        status = S.OUTSIDE_CONTRACT
    elif known:
        status = S.REGULAR_OFF
    else:
        # Legacy/unconfirmed contract or variable date without explicitly assigned shift:
        # no evidence of a rest day or missing expected shift.
        status = S.UNSPECIFIED
    return EmployeeCalendarDay(key,status,term_id,day_type,expected,shifts,missing,tuple(reasons))
