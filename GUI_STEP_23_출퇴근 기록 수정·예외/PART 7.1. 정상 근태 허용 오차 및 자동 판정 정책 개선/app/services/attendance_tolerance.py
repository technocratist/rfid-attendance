"""Timing eligibility only. Never rewrite a punch, break or payable interval."""
from dataclasses import asdict, dataclass, replace
from app.models.auth import SUPER_ADMIN
from app.repositories.attendance_tolerance import AttendanceToleranceRepository
from app.services.attendance_correction_service import AttendanceCorrectionService
from app.services.attendance_decision import require, audit, Validation, CorrectionError

DIRECTIONS = {"early_in":"조기 출근", "late_in":"지각 출근",
              "early_out":"조기 퇴근", "late_out":"지연 퇴근"}
EXACT = "정상 근무"
ALLOWED = "허용 범위 내 정상"


@dataclass(frozen=True)
class AttendanceToleranceSettings:
    enabled: bool = False
    early_in: int = 600
    late_in: int = 59
    early_out: int = 0
    late_out: int = 600
    early_in_on: bool = True
    late_in_on: bool = True
    early_out_on: bool = False
    late_out_on: bool = True
    auto_allocate: bool = True
    version: int = 0

    def __post_init__(self):
        for key, value in asdict(self).items():
            if key in DIRECTIONS:
                require(type(value) is int and 0 <= value <= 3600,
                        DIRECTIONS[key]+" 허용 시간은 0~3600초입니다.")
            elif key=="version":
                require(type(value) is int and value>=0,"버전 오류")
            else:
                require(type(value) is bool,"활성화 설정 오류")

    def limit(self, key):
        return getattr(self,key) if self.enabled and getattr(self,key+"_on") else 0

    def label(self):
        text = " · ".join(f"{label} {self.limit(k)}초" for k,label in DIRECTIONS.items())
        return f"v{self.version} "+(text if self.enabled else "정시 일치만 허용")

    def check(self, alerts):
        require(self.limit("late_in") < min(alerts.suspect, alerts.missing, alerts.late)*60,
                "지각 허용 시간은 지각 의심·미출근·지각 알림 기준보다 짧아야 합니다.")
        require(self.limit("late_out") < alerts.checkout*60,
                "지연 퇴근 허용 시간은 퇴근 누락 기준보다 짧아야 합니다.")
        return self


def read_policy(conn, branch):
    from app.services.attendance_alert import AttendanceAlertSettings
    db = AttendanceToleranceRepository(conn,branch)
    try:
        return AttendanceToleranceSettings(**db.load()).check(AttendanceAlertSettings.read(db))
    except (ValueError, TypeError):
        raise CorrectionError("근태 정책 저장값 확인 필요") from None


class AttendanceTolerancePolicy:
    @staticmethod
    def classify(cfg, start_delta, end_delta):
        flags = []
        if start_delta < -cfg.limit("early_in") or end_delta > cfg.limit("late_out"):
            flags.append("초과근무 의심")
        if start_delta > cfg.limit("late_in"):
            flags.append("지각 의심")
        if end_delta < -cfg.limit("early_out"):
            flags.append("조퇴 의심")
        return " · ".join(flags) or (ALLOWED if start_delta or end_delta else EXACT)

    @classmethod
    def evaluate(cls,cfg,r,p):
        return cls.classify(cfg,r.check_in_at-p.start_at,r.check_out_at-p.end_at)


class AttendanceToleranceService(AttendanceCorrectionService):
    def settings(self):
        with self._scope() as (repo,s):
            return read_policy(repo.conn,s.branch_id), s.role==SUPER_ADMIN

    def configure(self,old,new,reason):
        from app.services.attendance_alert import AttendanceAlertSettings
        reason = Validation.reason(reason)
        with self._scope(True) as (repo,s):
            require(s.role==SUPER_ADMIN,"최고 관리자 권한이 필요합니다.")
            require(type(new) is AttendanceToleranceSettings and old==read_policy(repo.conn,s.branch_id),
                    "정책 변경 감지 · 설정을 다시 여세요.")
            db = AttendanceToleranceRepository(repo.conn,s.branch_id)
            updated = replace(new,version=old.version+1).check(AttendanceAlertSettings.read(db))
            db.save(asdict(updated))
            audit(repo,s,"attendance_tolerance_settings",s.branch_id,asdict(old),asdict(updated),reason)
            return updated


def display_policy(conn,branch,first,last):
    """Locked history is never reclassified using today's rules."""
    from collections import defaultdict
    import json
    cfg = read_policy(conn,branch)
    locks = defaultdict(list)
    if cfg.enabled:
        for emp,a,b in conn.execute("""SELECT l.employee_id,first_day,last_day
            FROM v_attendance_locks l JOIN employees e USING(employee_id)
            WHERE e.branch_id=? AND first_day<=? AND last_day>=?""",(branch,last,first)):
            locks[emp].append((a,b))
    # Match the exact day revision, including a later revoke and re-confirm.
    archived = {}
    for emp,day,revision,raw in conn.execute("""SELECT d.employee_id,d.work_date,d.revision,a.after_json
            FROM work_day_status d JOIN employees e USING(employee_id)
            JOIN audit_logs a ON a.target_table='work_day_status' AND a.target_id=d.day_status_id
                AND a.branch_id=e.branch_id AND a.action='CONFIRM'
            WHERE e.branch_id=? AND d.work_date BETWEEN ? AND ? AND d.confirmed_at IS NOT NULL""",
            (branch,first,last)):
        try:
            data = json.loads(raw)
            if isinstance(data,dict) and data.get("revision")==revision and "tolerance_policy" in data:
                archived[emp,day] = AttendanceToleranceSettings(**data["tolerance_policy"])
        except (TypeError,ValueError,CorrectionError):
            continue

    def get(item):
        if (item.employee_id,item.work_date) in archived:
            return archived[item.employee_id,item.work_date]
        if cfg.enabled and not any(a<=item.work_date<=b for a,b in locks[item.employee_id]):
            return cfg
    return get


def annotate_records(conn,branch,items):
    """Timing hint only. Break and session eligibility stay in the bulk service."""
    from collections import defaultdict
    from app.repositories.calendar_query_repository import CalendarQueryRepository
    from app.services.calendar_statistics import shift_views
    if not items:
        return items
    first,last = min(x.work_date for x in items),max(x.work_date for x in items)
    lookup = display_policy(conn,branch,first,last)
    if not any((cfg:=lookup(r)) and cfg.enabled for r in items):
        return items
    repository = CalendarQueryRepository(conn)
    raw = repository.schedules.calendar_rows(branch,[x.employee_id for x in items],first,last)
    links = repository.active_links(branch,tuple(x.schedule_id for x in raw))
    plans = defaultdict(list)
    for p in shift_views(raw,links):
        if p.segments:
            plans[p.employee_id,p.work_date].append(p)
    def label(r):
        cfg = lookup(r)
        options = plans[r.employee_id,r.work_date]
        if (cfg and cfg.enabled and r.status=="COMPLETED" and r.check_out_at
                and r.check_in_event_id and r.check_out_event_id and len(options)==1):
            p = options[0]
            if p.kind=="NORMAL" and not p.substitution_ids and r.check_in_at<p.end_at and r.check_out_at>p.start_at:
                return replace(r,timing_label=AttendanceTolerancePolicy.evaluate(cfg,r,p))
        return r
    return tuple(map(label,items))
