"""Differences are observations, never approvals or payable amounts."""
from app.models.schedule_comparison import (
    ScheduleComparisonView, ScheduleMatchType as M, ScheduleReviewFlag as F,
)


def difference(actual, planned):
    return None if actual is None or planned is None else actual - planned


class ScheduleComparisonPolicy:
    @staticmethod
    def compare(kind, plans, records, now, policy=None):
        owner = (plans or records)[0]
        flags = set()
        values = {}

        def result():
            if flags - {F.UPCOMING, F.IN_PROGRESS, F.EXCLUDED, F.MATCHED, F.TOLERATED}:
                flags.add(F.REVIEW_REQUIRED)
            return ScheduleComparisonView(owner.employee_id, owner.work_date, kind,
                                          plans, records, frozenset(flags), **values)

        if kind == M.EXCLUDED:
            flags.add(F.EXCLUDED)
            return result()
        for r in records:
            if r.clock_suspect:
                flags.add(F.CLOCK_UNTRUSTED)
            if r.invalid or r.status in ("REVIEW", "LONG_OPEN"):
                flags.add(F.REVIEW_REQUIRED)
            if r.check_out_at is not None and r.break_seconds is None:
                flags.add(F.BREAK_UNCONFIRMED)
            if r.check_out_at is None:
                expired = r.status == "LONG_OPEN" or any(
                    s.start_at <= r.check_in_at < s.end_at <= now
                    for p in plans for s in p.segments)
                flags.add(F.MISSING_CHECK_OUT if expired else F.IN_PROGRESS)
        if not plans:
            flags.add(F.UNSCHEDULED)
            return result()
        p = plans[0]
        start, end = p.segments[0].start_at, p.segments[-1].end_at
        if not records:
            flags.add(F.UPCOMING if now < start else F.MISSING_CHECK_IN)
            return result()
        if any(x.effective_break_seconds is None for x in plans):
            flags.add(F.BREAK_UNCONFIRMED)
        if kind != M.ONE_TO_ONE or len(p.segments) != 1:
            # A gap occupied by a substitute cannot be paid twice.
            flags.add(F.ALLOCATION_REQUIRED)
            return result()
        r = records[0]
        if r.invalid or r.clock_suspect:
            return result()
        values["start_delta"] = r.check_in_at - start
        if r.check_in_at > start:
            flags.add(F.LATE_SUSPECTED)
        if r.check_out_at is None:
            return result()
        values.update(end_delta=r.check_out_at-end,
                      gross_delta=difference(r.gross_seconds, p.gross_seconds),
                      break_delta=difference(r.break_seconds, p.effective_break_seconds),
                      net_delta=difference(r.net_seconds, p.net_seconds))
        if r.check_out_at < end:
            flags.add(F.EARLY_LEAVE_SUSPECTED)
        if r.check_out_at > end or (values["net_delta"] or 0) > 0:
            flags.add(F.OVERTIME_SUSPECTED)
        if values["break_delta"]:
            flags.add(F.BREAK_MISMATCH)
        if p.substitution_ids and p.kind != "SUBSTITUTE" and (
                r.check_in_at < start and p.start_at < start or
                r.check_out_at > end and p.end_at > end):
            flags.add(F.ALLOCATION_REQUIRED)
        if r.gross_seconds is not None and r.gross_seconds > 86400:
            flags.add(F.ALLOCATION_REQUIRED)
        if r.status == "COMPLETED" and F.ALLOCATION_REQUIRED not in flags:
            values["comparable_net_seconds"] = r.net_seconds
        if (policy and policy.enabled and p.kind=="NORMAL" and not p.substitution_ids
                and r.status=="COMPLETED" and end<=now and r.check_out_at<=now
                and flags <= {F.LATE_SUSPECTED,F.EARLY_LEAVE_SUSPECTED,F.OVERTIME_SUSPECTED}):
            from app.services.attendance_tolerance import AttendanceTolerancePolicy, ALLOWED
            if AttendanceTolerancePolicy.evaluate(policy,r,p)==ALLOWED:
                flags = {F.TOLERATED}
            elif r.check_in_at<start:
                flags.add(F.OVERTIME_SUSPECTED)
        if not flags:
            flags.add(F.REVIEW_REQUIRED if any(values[k] for k in
                      ("start_delta","end_delta","gross_delta","net_delta")) else F.MATCHED)
        return result()
