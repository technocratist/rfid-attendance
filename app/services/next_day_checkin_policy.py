"""STEP 23.6. Read effective plans in the RFID writer's own snapshot."""
from dataclasses import dataclass
from datetime import timedelta

from app.infrastructure.system_clock import local_datetime
from app.models.work_schedule import WorkScheduleError
from app.repositories.calendar_query_repository import CalendarQueryRepository
from app.services.calendar_statistics import shift_views

ROLLOVER = "PREVIOUS_CHECKOUT_MISSING"
AMBIGUOUS = "SHIFT_DIRECTION_UNCLEAR"
LOCKED = "ATTENDANCE_PERIOD_LOCKED"
# Small operational windows, not thresholds for late or paid time.
EARLY = 3600
EDGE = 1800


@dataclass(frozen=True, order=True)
class Interval:
    start: int
    end: int
    day: str
    schedule_id: str


class NextDayCheckInPolicy:
    """None delegates to the existing duration, button and toggle rules."""
    @staticmethod
    def decide(old, now, action, maximum, plans, *, blocked=False):
        day = local_datetime(now).date().isoformat()
        if not old:
            if action == "AUTO" and any(abs(now-p.end) <= EDGE for p in plans):
                return AMBIGUOUS
            return None
        start = old["check_in_at"]
        if old["status"] != "OPEN" or now <= start:
            return None
        prior = [p for p in plans if p.start-EARLY <= start < p.end]
        # Prefer a shift actually in progress to an adjacent future start.
        active = [p for p in prior if p.start <= start]
        prior = active or prior
        upcoming = [p for p in plans if p.start > start and p not in prior
                    and p.start-EARLY <= now < p.end]
        # Never close a session on a plausible early arrival for tomorrow,
        # or split it when a different night shift is already in progress.
        if action == "AUTO" and any(p.day != day for p in upcoming):
            return AMBIGUOUS
        next_plans = [p for p in upcoming if p.day == day]
        other_day = day > old["work_date"]
        if not other_day:
            if action == "AUTO" and next_plans:
                return AMBIGUOUS
            return None
        elapsed = now-start
        if len(prior)>1:
            return AMBIGUOUS
        previous = prior[0] if prior else None
        # Overnight or consecutive shifts: midnight by itself proves nothing.
        if previous and now <= previous.end:
            if next_plans and action == "AUTO":
                return AMBIGUOUS
            return None
        if action == "CHECK_OUT":
            # A new shift is not a reliable closing time for yesterday's work.
            if next_plans and (not previous or now-previous.end > EDGE):
                return AMBIGUOUS
            return None
        if blocked or len(next_plans)>1:
            return AMBIGUOUS
        if next_plans:
            candidate = next_plans[0]
            if previous:
                if (candidate.schedule_id == previous.schedule_id or
                        candidate.start <= previous.end or now-previous.end <= EDGE):
                    return AMBIGUOUS
            elif elapsed <= maximum:
                return AMBIGUOUS
            # Do not split a continuous overnight chain or a partially
            # substituted shift just because a second date appeared.
            if any(p.day < day and p.end >= candidate.start and p.end > start
                   for p in plans):
                return AMBIGUOUS
            if action == "AUTO":
                if (not previous or now < candidate.start or
                        now >= candidate.end-EDGE or now-candidate.start > EARLY
                        or any(abs(now-p.end)<=EDGE for p in plans)):
                    return AMBIGUOUS
            return ROLLOVER
        # Never infer a new shift from a cancelled or already finished plan.
        if action == "CHECK_IN" and elapsed > maximum and not any(
                p.day == day or p.end >= now-EDGE for p in plans):
            return ROLLOVER
        if action == "AUTO" and (not previous or now-previous.end > EDGE):
            return AMBIGUOUS
        return None


class AttendanceSessionPolicy:
    def __init__(self,conn,branch,employee):
        self.conn,self.branch,self.employee=conn,branch,employee

    def locked(self,day):
        return self.conn.execute("""SELECT 1 FROM v_attendance_locks WHERE
            employee_id=? AND first_day<=? AND last_day>=? LIMIT 1""",
            (self.employee,day,day)).fetchone() is not None

    def evaluate(self,old,now,action,maximum):
        today=local_datetime(now).date()
        day=today.isoformat()
        if self.locked(day) or (old and self.locked(old["work_date"])):
            return LOCKED
        if not old and action != "AUTO":
            return None
        repo=CalendarQueryRepository(self.conn)
        # Two bounded date ranges even if the forgotten shift is years old.
        dates={today}
        if old:
            dates.add(local_datetime(old["check_in_at"]).date())
        rows={}
        try:
            for date in sorted(dates):
                first=(date-timedelta(days=1)).isoformat()
                for item in repo.schedules.calendar_rows(self.branch,[self.employee],first,(date+timedelta(days=1)).isoformat()):
                    rows[item.schedule_id]=item
            shifts=shift_views(rows.values(),repo.active_links(self.branch,tuple(rows)))
        except WorkScheduleError:
            return AMBIGUOUS
        plans=[Interval(part.start_at,part.end_at,s.work_date,s.schedule_id)
               for s in shifts for part in s.segments]
        blocked = (any(s.work_date==day for s in shifts) and not any(p.day==day for p in plans))
        if old and day>old["work_date"]:
            blocked = blocked or bool(self.conn.execute("""SELECT 1 FROM work_day_status
                WHERE employee_id=? AND work_date=? AND (day_type IN ('OFF','WEEKLY_REST','HOLIDAY')
                OR attendance_status IN ('APPROVED_LEAVE','PAID_LEAVE','NOT_REQUIRED'))
                UNION ALL SELECT 1 FROM employee_leaves WHERE employee_id=? AND status='APPROVED'
                AND start_date<=? AND end_date>=? LIMIT 1""",
                (self.employee,day,self.employee,day,day)).fetchone())
        return NextDayCheckInPolicy.decide(old,now,action,maximum,plans,blocked=blocked)
