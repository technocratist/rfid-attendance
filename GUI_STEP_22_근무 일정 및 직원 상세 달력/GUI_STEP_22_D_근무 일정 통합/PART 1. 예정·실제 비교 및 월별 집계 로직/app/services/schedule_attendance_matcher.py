"""Connected components of the per-employee shift/session overlap graph."""
from bisect import bisect_right
from collections import defaultdict
from app.models.schedule_comparison import ScheduleMatchType as Match


class ScheduleAttendanceMatcher:
    @staticmethod
    def groups(shifts, records):
        people = defaultdict(lambda: ([], []))
        for shift in shifts:
            if shift.segments:
                people[shift.employee_id][0].append(shift)
            else:
                yield Match.EXCLUDED, (shift,), ()
        for record in records:
            if record.status == "VOID":
                yield Match.EXCLUDED, (), (record,)
            else:
                people[record.employee_id][1].append(record)
        for plans, sessions in people.values():
            # shift_views has checked that effective segments are disjoint.
            spans = sorted((s.start_at, s.end_at, i) for i, p in enumerate(plans)
                           for s in p.segments)
            ends = [x[1] for x in spans]
            offset = len(plans)
            graph = [set() for _ in range(offset + len(sessions))]
            for j, r in enumerate(sessions, offset):
                # OPEN has only one observed instant. Never extend it to "now".
                start = r.check_in_at
                stop = max(start + 1, r.check_out_at or start)
                k = bisect_right(ends, start)
                while k < len(spans) and spans[k][0] < stop:
                    i = spans[k][2]
                    graph[i].add(j)
                    graph[j].add(i)
                    k += 1
            seen = set()
            for root in range(len(graph)):
                if root in seen:
                    continue
                stack = [root]
                group = set()
                while stack:
                    n = stack.pop()
                    if n not in group:
                        group.add(n)
                        stack.extend(graph[n] - group)
                seen.update(group)
                ps = tuple(plans[n] for n in sorted(group) if n < offset)
                rs = tuple(sessions[n-offset] for n in sorted(group) if n >= offset)
                if not ps:
                    kind = Match.ATTENDANCE_ONLY
                elif not rs:
                    kind = Match.SCHEDULE_ONLY
                elif len(ps) == 1:
                    kind = Match.ONE_TO_ONE if len(rs) == 1 else Match.ONE_TO_MANY
                else:
                    kind = Match.MANY_TO_ONE if len(rs) == 1 else Match.MANY_TO_MANY
                yield kind, ps, rs
