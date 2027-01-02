"""Branch-scoped review queue. A suggestion is never an attendance decision."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from app.database.schema_versions import schema_version
from app.infrastructure.system_clock import local_datetime
from app.models.attendance_query import AttendanceQueryCriteria
from app.models.calendar_query import CalendarQueryCriteria
from app.models.schedule_comparison import ScheduleReviewFlag as F
from app.repositories.schedule_comparison_repository import ScheduleComparisonRepository
from app.services.attendance_correction_service import AttendanceCorrectionService, CorrectionError, CorrectionConflict
from app.services.attendance_query_service import AttendanceQueryService
from app.services.calendar_statistics import shift_views
from app.services.schedule_attendance_matcher import ScheduleAttendanceMatcher
from app.services.schedule_comparison_policy import ScheduleComparisonPolicy
from app.services.schedule_generation_policy import day_epoch

FILTERS=("검토 필요","전체","미확정","출근 누락","퇴근 누락","근무 중","장시간","시간 이상",
         "근무 중복","휴게 확인","예정 차이","배분 필요","태그 검토","배분 완료","승인 휴가","판정 저장","확정·보호","무효")


@dataclass(frozen=True)
class Person:
    key: str
    name: str
    code: str
    workplace: str | None

    @property
    def title(self):
        return f"{self.name} ({self.code})"


@dataclass(frozen=True)
class Item:
    key: str
    person: Person
    day: str
    tags: tuple
    plans: tuple = ()
    start: int | None = None
    end: int | None = None
    revision: int | None = None
    detail: str = ""
    rest: int | None = None

    def matches(self,keyword,workplace,kind):
        p=self.person
        return (kind=="전체" or kind in self.tags) and (
            workplace is None or workplace==(p.workplace or "")) and (
            keyword.strip().casefold() in p.title.casefold())


class AttendanceReviewService:
    def __init__(self,access,*,now=None):
        self.query=AttendanceQueryService(access,now=now)
        self.edits=AttendanceCorrectionService(access,**({"now":now} if now else {}))

    def search(self,first,last):
        try:
            a,b=date.fromisoformat(first),date.fromisoformat(last)
        except (ValueError,TypeError):
            raise CorrectionError("시작일과 종료일을 선택하세요.") from None
        if not date(1970,1,1)<=a<=b<=date(9998,12,31) or (b-a).days>365:
            raise CorrectionError("조회 기간은 시작일부터 최대 366일입니다. 날짜 순서를 확인하세요.")
        with self.query._scope() as (repo,_,session):
            if schema_version(repo.conn) not in (11, 12):
                raise CorrectionError("근태 관리에는 PART 1의 v11~v12 DB가 필요합니다.")
            now,maximum=self.query._clock(repo)
            return self._load(repo,session.branch_id,a,b,now,maximum)

    def _load(self,repo,branch,a,b,now,maximum):
        c=repo.conn
        first,last=a.isoformat(),b.isoformat()
        people={r[0]:Person(*r) for r in c.execute("""SELECT employee_id,name,employee_code,
            workplace_code FROM employees WHERE branch_id=? AND deleted_at IS NULL
            ORDER BY name,employee_code""",(branch,))}
        locks=defaultdict(list)
        for emp,x,y in c.execute("""SELECT l.employee_id,first_day,last_day FROM v_attendance_locks l
            JOIN employees e ON e.employee_id=l.employee_id WHERE e.branch_id=? AND
            first_day<=? AND last_day>=?""",(branch,last,first)):
            locks[emp].append((x,y))

        leave=defaultdict(list)
        for emp,x,y in c.execute("""SELECT l.employee_id,start_date,end_date FROM employee_leaves l
                JOIN employees e USING(employee_id) WHERE e.branch_id=? AND l.status='APPROVED'
                AND start_date<=? AND end_date>=?""",(branch,last,first)):
            leave[emp].append((x,y))
        decided={(x,y):status for x,y,status in c.execute("""SELECT employee_id,work_date,attendance_status
            FROM work_day_status JOIN employees USING(employee_id) WHERE branch_id=?
            AND work_date BETWEEN ? AND ? AND attendance_status NOT IN ('PENDING','REVIEW')""",
            (branch,first,last))}
        allocated={x[0] for x in c.execute("""SELECT DISTINCT record_id FROM attendance_allocations
            JOIN attendance_records USING(record_id) WHERE branch_id=? AND work_date BETWEEN ? AND ?""",
            (branch,first,last))}
        stale={x[0] for x in c.execute("""SELECT DISTINCT r.record_id FROM attendance_records r
            JOIN attendance_allocations a ON a.record_id=r.record_id
            JOIN work_schedules s ON s.schedule_id=a.schedule_id
            LEFT JOIN audit_logs l ON l.rowid=(SELECT max(h.rowid) FROM audit_logs h
             WHERE h.target_table='attendance_allocations' AND h.target_id=r.record_id AND h.branch_id=r.branch_id)
            WHERE r.branch_id=? AND r.work_date BETWEEN ? AND ? AND
              (s.status<>'PLANNED' OR json_extract(l.after_json,'$.record_revision') IS NOT r.revision
               OR NOT EXISTS(SELECT 1 FROM json_each(l.after_json,'$.schedule_versions') v
                             WHERE v.key=s.schedule_id AND v.value=s.revision))""",(branch,first,last))}
        result=[]
        def add(key,emp,day,tags,*,locked=False,**kwargs):
            if emp not in people or not first<=day<=last:
                return
            if (emp,day) in decided and key[:2] in ("r:","s:") and not (
                key.startswith("r:") and (decided[(emp,day)]!="WORKED" or key[2:] not in allocated or key[2:] in stale)):
                tags.append("판정 저장")
            if "무효" not in tags:
                if locked or any(x<=day<=y for x,y in locks[emp]):
                    tags.append("확정·보호")
                else:
                    if set(tags)-{"근무 중","승인 휴가","배분 완료"} and "판정 저장" not in tags:
                        tags.append("검토 필요")
                    tags.append("미확정")
            result.append(Item(key,people[emp],day,tuple(dict.fromkeys(tags)),**kwargs))

        # STEP 22-D effective intervals include partial substitutions and adjacent days.
        _,raw,links,cancelled,actual=ScheduleComparisonRepository(repo).load(
            branch,CalendarQueryCriteria(a.year,a.month),a,b,now,maximum)
        groups={}
        overlaps=set()
        latest={}
        for r in sorted(actual,key=lambda r:r.check_in_at):
            if r.status=="VOID":
                continue
            prior=latest.get(r.employee_id)
            if prior and prior.check_out_at>r.check_in_at:
                overlaps.update((prior.record_id,r.record_id))
            if r.check_out_at and (not prior or prior.check_out_at<r.check_out_at):
                latest[r.employee_id]=r
        from app.services.attendance_tolerance import display_policy
        policy=display_policy(c,branch,first,last)
        for kind,plans,records in ScheduleAttendanceMatcher.groups(shift_views(raw,links,cancelled),actual):
            row=ScheduleComparisonPolicy.compare(kind,plans,records,now,policy((plans or records)[0]))
            times=tuple((s.start_at,s.end_at) for p in plans for s in p.segments)
            if not records and F.MISSING_CHECK_IN in row.flags:
                if any(x<=row.work_date<=y for x,y in leave[row.employee_id]):
                    add("s:"+plans[0].schedule_id,row.employee_id,row.work_date,["승인 휴가"],
                        plans=times,detail="승인 휴가 · 미출근 검사 제외")
                    continue
                add("s:"+plans[0].schedule_id,row.employee_id,row.work_date,["출근 누락"],
                    plans=times,detail="예정 일정에 연결된 출근 없음")
            for record in records:
                groups[record.record_id]=(row.flags,times)

        sql,args=repo._filtered(branch,AttendanceQueryCriteria(start_date=first,end_date=last),now,maximum)
        for r in c.execute(sql+"""SELECT f.*,r.missing_checkout FROM filtered f JOIN attendance_records r
            ON r.record_id=f.record_id""",args):
            rid=r["record_id"]
            flags,times=groups.get(rid,(set(),()))
            start,end=r["check_in_at"],r["check_out_at"]
            tags=[]
            if end is None:
                tags.append("퇴근 누락" if r["missing_checkout"] or F.MISSING_CHECK_OUT in flags
                            or now-start>maximum else "근무 중")
            if (end if end is not None else now)-start>maximum:
                tags.append("장시간")
            if r["invalid_time"] or F.CLOCK_UNTRUSTED in flags:
                tags.append("시간 이상")
            if rid in overlaps:
                tags.append("근무 중복")
            if r["invalid_break"] or flags & {F.BREAK_UNCONFIRMED,F.BREAK_MISMATCH}:
                tags.append("휴게 확인")
            if rid in stale:
                tags.append("배분 필요")

            elif rid in allocated:
                tags.append("배분 완료")
                flags=flags-{F.ALLOCATION_REQUIRED}
            elif F.ALLOCATION_REQUIRED in flags or (times and r["persisted_status"]=="COMPLETED"):
                tags.append("배분 필요")
            if flags & {F.LATE_SUSPECTED,F.EARLY_LEAVE_SUSPECTED,F.OVERTIME_SUSPECTED,F.UNSCHEDULED}:
                tags.append("예정 차이")
            if r["query_status"]=="REVIEW" or (not tags and F.REVIEW_REQUIRED in flags):
                tags.append("검토 필요")
            if (r["employee_id"],r["work_date"]) in decided and (rid not in allocated or rid in stale):
                tags.append("검토 필요")
            if r["persisted_status"]=="VOID":
                tags=["무효"]
            add("r:"+rid,r["employee_id"],r["work_date"],tags,plans=times,start=start,end=end,
                revision=r["revision"],locked=r["confirmed_at"] is not None,
                detail=" · ".join(sorted(f.value for f in flags)),
                rest=r["break_seconds"] if r["no_break_confirmed"] or r["break_count"] else None)

        for event,emp,t,reason,src in c.execute("""SELECT e.event_id,a.employee_id,e.tagged_at,e.reason,e.input_source
            FROM attendance_events e JOIN card_assignments a ON a.assignment_id=e.assignment_id
            AND a.branch_id=e.branch_id WHERE e.branch_id=? AND e.outcome='REVIEW'
            AND e.tagged_at>=? AND e.tagged_at<? AND NOT EXISTS(
            SELECT 1 FROM attendance_event_reviews v WHERE v.event_id=e.event_id
            AND v.resolution IN ('LINKED','IGNORED'))""",(branch,day_epoch(a),day_epoch(b)+86400)):
            evidence=reason=="NO_OPEN_SESSION" and src=="HID"
            add(("e:" if evidence else "t:")+event,emp,local_datetime(t).date().isoformat(),
                ["출근 누락","태그 검토"] if evidence else ["태그 검토"],end=t,
                detail=reason if reason in ("NO_OPEN_SESSION","SHIFT_DIRECTION_UNCLEAR",
                "ATTENDANCE_PERIOD_LOCKED","CLOCK_REVERSED","ALREADY_CHECKED_IN") else "REVIEW")
        result.sort(key=lambda x:(x.day,x.start or x.end or 0,x.key),reverse=True)
        return tuple(people.values()),tuple(result)

    def original(self,item):
        """Return only observed timestamps. Never expose raw card or input fields."""
        with self.edits._scope() as (repo,session):
            row=repo.get(item.key[2:])
            if not row or row.employee_id!=item.person.key or row.revision!=item.revision:
                raise CorrectionConflict("목록이 변경되었습니다. 다시 조회하세요.")
            def event(key):
                hit=repo.conn.execute("SELECT tagged_at FROM attendance_events WHERE branch_id=? AND event_id=?",
                                      (session.branch_id,key)).fetchone()
                return hit[0] if hit else None
            linked=repo.conn.execute("""SELECT e.tagged_at FROM attendance_event_reviews v
                JOIN attendance_events e ON e.event_id=v.event_id WHERE v.record_id=?
                AND e.branch_id=? AND v.resolution='LINKED' AND e.reason='NO_OPEN_SESSION'""",
                (row.record_id,session.branch_id)).fetchone()
            return row,event(row.check_in_event_id),event(row.check_out_event_id) or (linked[0] if linked else None)
