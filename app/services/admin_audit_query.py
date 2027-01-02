"""Authenticated read-only audit view; no raw JSON/credential leaves this service.

Each business category defines an explicit safe display projection.
Raw snapshots and arbitrary text are never returned to the GUI.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import sqlite3
from uuid import UUID

from app.database.connection import get_connection
from app.models.contract_schedule import clock_label, weekday_label
from app.database.schema_versions import schema_version, ROLE_SCHEMA_VERSIONS
from app.infrastructure.system_clock import KST, local_datetime, today_kst
from app.models.audit import AuditActor
from app.models.employee import WORKPLACES
from app.models.rfid_card import CARD_STATUS_LABELS
from app.models.auth import AdminPermissionDenied, SessionRequired, SUPER_ADMIN
from app.services.admin_session_access import AdminSessionAccess
from app.services.audit_service import AuditService

CATEGORIES = {"": "전체", "admin_auth": "인증 / 세션", "admin_users": "관리자 계정",
              "employees": "직원 관리", "employment_terms": "근로계약 관리",
              "rfid_cards": "RFID 카드 관리", "card_assignments": "RFID 카드 할당",
              "work_schedules": "근무 일정 관리", "work_day_status": "휴무·일별 근태",
              "work_schedule_substitutions": "대타근무 관리"}
SCHEDULE_GROUP = "schedule_all"
ATTENDANCE_TABLES={"minimum_wages":"급여 정책 · 최저시급","attendance_tolerance_settings":"자동 판정 설정","attendance_alert_settings":"근태 알림 설정","attendance_alerts":"근태 알림","attendance_records":"근무 기록","attendance_event_reviews":"태그 검토",
                   "employee_leaves":"휴가·승인 결근","attendance_allocations":"실적 배분",
                   "weekly_attendance_confirmations":"주별 근태"}
CATEGORIES.update(ATTENDANCE_TABLES)
CATEGORIES[SCHEDULE_GROUP]="일정·휴무·대타 전체"
SCHEDULE_TABLES=("work_schedules","work_day_status","work_schedule_substitutions")
SUB_EVENTS = {"SUBSTITUTION_CREATE": ("대타 등록","success"),
              "SUBSTITUTION_MODIFY": ("대타 수정","warning"),
              "SUBSTITUTION_REPLACE": ("대타 교체","warning"),
              "SUBSTITUTION_CANCEL": ("대타 취소","ended")}
EVENTS = {
    "MISSING_CHECK_IN":("미출근 감지","warning"),"MISSING_CHECK_OUT":("퇴근 누락 감지","warning"),
    "LATE_CHECK_IN":("지각 출근 감지","warning"),"LONG_WORKING":("장시간 근무 감지","warning"),
    "CHECK_IN_RESOLVED":("미출근 해소","success"),"CHECK_OUT_RESOLVED":("퇴근 누락 해소","success"),
    "ALERT_CANCELLED":("알림 대상 제외","ended"),"ALERT_ACKNOWLEDGED":("알림 관리자 확인","success"),
    "CONFIRM": ("근태 확정","success"), "REVOKE": ("확정 해제","warning"),
    "VOID": ("근무 무효","ended"), "REVIEW": ("근무 검토","warning"),
    "LOGIN_SUCCESS": ("로그인 성공", "success"),
    "LOGIN_FAILED": ("로그인 실패", "failure"),
    "LOGIN_LOCKED": ("로그인 잠금", "warning"),
    "LOGIN_BLOCKED": ("잠금 중 접속 차단", "warning"),
    "LOGOUT": ("로그아웃", "ended"),
    "SESSION_EXPIRED": ("자동 로그아웃", "ended"),
    "SESSION_REVOKED": ("세션 강제 종료", "warning"),
    "PASSWORD_VERIFY_FAILED": ("비밀번호 검증 실패", "failure"),
    "PASSWORD_VERIFY_BLOCKED": ("비밀번호 검증 차단", "warning"),
    "CREATE": ("계정 등록", "success"),
    "UPDATE": ("계정 변경", "warning"),
}
CARD_EVENTS = {
    "RFID_CARD_CREATED": ("카드 신규 등록","success"),
    "RFID_CARD_UPDATED": ("카드 정보 수정","warning"),
    "RFID_CARD_ASSIGNED": ("카드 할당","success"),
    "RFID_CARD_REVOKED": ("카드 회수","ended"),
    "RFID_CARD_REASSIGNED_RETURN": ("재할당 전 회수","ended"),
    "RFID_CARD_REASSIGNED": ("카드 재할당","success"),
    "RFID_CARD_ACTIVATED": ("카드 활성화","success"),
    "RFID_CARD_DEACTIVATED": ("카드 비활성화","warning"),
    "RFID_CARD_LOST": ("분실 카드 처리","warning"),
    "RFID_CARD_DAMAGED": ("파손 카드 처리","warning"),
    "RFID_CARD_DEFECTIVE": ("불량 카드 처리","warning"),
    "RFID_CARD_RETIRED": ("카드 폐기","ended"),
    "RFID_CARD_INCIDENT_RETURN": ("사고 카드 회수","warning"),
    "RFID_CARD_REPLACEMENT_ASSIGNED": ("대체 카드 할당","success"),
}
CARD_TABLES = ("rfid_cards","card_assignments")
REASONS = {key: value[0] for key, value in EVENTS.items()} | {
    "MANUAL": "수동 로그아웃", "APP_CLOSED": "프로그램 정상 종료",
    "RELOGIN": "다른 로그인으로 교체", "PASSWORD_CHANGED": "비밀번호 변경 후 로그아웃",
    "IDLE_TIMEOUT": "미사용 시간 초과", "ACCOUNT_CHANGED": "계정 정보 또는 권한 변경",
    "AUTH_ERROR": "인증 상태 확인 실패",
    **{s: s for s in (
        "최초 관리자 계정 설정", "최초 관리자 회원가입", "추가 관리자 계정 등록",
        "관리자 계정 활성화", "관리자 계정 비활성화", "관리자 계정 논리적 삭제",
        "관리자 비밀번호 변경", "STEP 18.8.1 최고 관리자 지정 (스키마 마이그레이션)",
    )},
}
FIELD_LABELS = {
    "is_active": "활성 상태", "role": "권한", "deleted_at": "삭제 시각",
    "deleted_by": "삭제 관리자 ID", "username": "아이디",
    "display_name": "이름", "password_hash": "비밀번호 (값 비공개)",
}
EMPLOYEE_REASONS = {s: s for s in (
    "직원 신규 등록", "직원 기본 정보 수정", "직원 재직 상태 변경", "직원 논리적 삭제",
)}
EMPLOYEE_FIELD_LABELS = {
    "employee_code": "사번 (값 비공개)", "name": "이름 (값 비공개)",
    "phone": "전화번호 (값 비공개)", "position": "직책 (값 비공개)",
    "hired_on": "입사일", "resigned_on": "퇴직일", "status": "재직 상태",
    "branch_id": "단말기 지점", "workplace_code": "소속 지점",
    "deleted_at": "삭제 시각", "deleted_by": "삭제 관리자",
}
EMPLOYEE_STATUS_LABELS = {"ACTIVE": "재직", "INACTIVE": "휴직 / 비활성", "RESIGNED": "퇴직"}
TERM_REASONS = {s: s for s in (
    "근로계약 신규 등록", "근로계약 정보 정정", "근로계약 조건 변경",
    "근로계약 조건 변경 (이전 계약 종료)", "근로계약 갱신", "근로계약 갱신 (이전 계약 종료)",
)}
TERM_FIELD_LABELS = {
    "variable_shifts": "날짜별 예정 근무", "weekday_templates": "요일별 시간표",
    "effective_from": "적용 시작일", "effective_to": "적용 종료일 (미포함)",
    "hourly_wage_krw": "계약 시급", "schedule_type": "근무 유형",
    "weekly_contract_seconds": "주 순근로시간", "weekly_contract_days": "주 소정근로일수",
    "normal_worker_days_per_week": "통상근로자 주 근무일수",
    "week_start_weekday": "주 시작 요일", "weekly_rest_weekday": "주휴일",
    "daily_scheduled_seconds": "일 근무시간 (휴게 포함)", "daily_break_seconds": "일 휴게시간",
    "conditions_confirmed": "근무조건 확인", "note": "메모 (값 비공개)",
    "work_weekday_mask": "정상 근무 요일", "work_start_minute": "근무 시작",
    "work_end_minute": "근무 종료", "break_start_minute": "휴게 시작", "break_end_minute": "휴게 종료",
}
PAGE_SIZE = 100


class AuditQueryError(ValueError):
    """Safe validation error."""


class AuditQueryUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("감사 로그 조회 실패 · DB 및 설정을 확인한 후 다시 조회하세요.")


def _date(value):
    if not isinstance(value, str):
        raise AuditQueryError("날짜는 YYYY-MM-DD 형식으로 입력하세요.")
    if not value.strip():
        return None
    try:
        result = date.fromisoformat(value.strip())
        if result.isoformat() != value.strip() or result.year < 1970 or result.year > 9998:
            raise ValueError
        return result
    except ValueError:
        raise AuditQueryError("날짜는 YYYY-MM-DD 형식(1970~9998년)으로 입력하세요.") from None


@dataclass(frozen=True)
class AuditQuery:
    category: str = ""
    action: str = ""
    search: str = ""
    start: str = ""
    end: str = ""
    page: int = 0
    employee_id: str | None = None

    def filters(self):
        if self.category not in CATEGORIES or (self.action and self.action not in EVENTS and self.action not in CARD_EVENTS and self.action not in SUB_EVENTS):
            raise AuditQueryError("조회할 업무 유형 및 이벤트를 확인하세요.")
        if not isinstance(self.search, str) or len(self.search.strip()) > 100:
            raise AuditQueryError("관리자 검색어는 100자 이내로 입력하세요.")
        if type(self.page) is not int or not 0 <= self.page <= 10_000_000:
            raise AuditQueryError("잘못된 조회 페이지입니다.")
        if self.employee_id is not None and (
                not isinstance(self.employee_id, str) or not 1 <= len(self.employee_id) <= 128
                or any(not c.isprintable() for c in self.employee_id)):
            raise AuditQueryError("직원 조회 범위를 확인하세요.")
        first, last = _date(self.start), _date(self.end)
        today = today_kst()
        if any(day is not None and day > today for day in (first, last)):
            raise AuditQueryError("오늘 이후의 날짜는 조회할 수 없습니다.")
        if first and last and first > last:
            raise AuditQueryError("시작일은 종료일보다 늦을 수 없습니다.")
        def midnight(day):
            return int(datetime.combine(day, datetime.min.time(), KST).timestamp())
        tables = tuple(key for key in CATEGORIES if key and key!=SCHEDULE_GROUP)
        if self.action in CARD_EVENTS:
            tables = CARD_TABLES
        if self.action in SUB_EVENTS:
            tables = ("work_schedule_substitutions",)
        by_reason = self.action in CARD_EVENTS or self.action in SUB_EVENTS
        group=self.category==SCHEDULE_GROUP
        if group:
            if self.action in CARD_EVENTS:
                raise AuditQueryError("일정 업무에 해당하는 이벤트를 선택하세요.")
            tables=tuple(t for t in tables if t in SCHEDULE_TABLES)
        return dict(target_tables=tables,
                    target_table=None if group else self.category or None,
                    action=None if by_reason else self.action or None,
                    **({"reason":self.action} if by_reason else {}),
                    admin_search=self.search.strip() or None,
                    start_at=midnight(first) if first else None,
                    end_at=midnight(last + timedelta(days=1)) if last else None,
                    limit=PAGE_SIZE + 1, offset=self.page * PAGE_SIZE,
                    **({'employee_id': self.employee_id} if self.employee_id is not None else {}))


@dataclass(frozen=True)
class AuditViewRow:
    audit_id: str
    timestamp: str
    category: str
    event: str
    status: str
    actor: str
    target: str
    reason: str
    detail: str


@dataclass(frozen=True)
class AuditViewPage:
    rows: tuple[AuditViewRow, ...]
    page: int
    has_next: bool


def _text(value, length=120):
    return "".join(c if c.isprintable() else " " for c in str(value))[:length]


def _time(value):
    if type(value) is not int:
        return "—"
    try:
        return local_datetime(value).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return "시각 확인 필요"


def _id(value):
    # Only canonical UUIDs are displayed, not arbitrary strings from a log.
    try:
        return str(UUID(value)) if isinstance(value, str) else "—"
    except (ValueError, TypeError, AttributeError):
        return "—"


def _identity(admin_id, accounts):
    if admin_id is None or admin_id == "UNKNOWN_ACCOUNT":
        return "알 수 없는 계정"
    identity = accounts.get(admin_id)
    if identity is None:
        return "계정 정보 없음"
    username, name, deleted_at = identity
    return f"{_text(name)} ({_text(username)})" + (" [삭제됨]" if deleted_at is not None else "")


def _object(raw, *, max_chars=100_000):
    if not isinstance(raw, str) or len(raw) > max_chars:
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, RecursionError):
        return {}


def _account_snapshot(raw):
    obj = _object(raw)
    fields = []
    if type(obj.get("is_active")) is int and obj["is_active"] in (0, 1):
        fields.append("활성 상태: " + ("활성" if obj["is_active"] else "비활성"))
    if isinstance(obj.get("role"), str) and obj["role"] in ("ADMIN", SUPER_ADMIN):
        fields.append("권한: " + ("최고 관리자" if obj["role"] == SUPER_ADMIN else "일반 관리자"))
    if "deleted_at" in obj and (obj["deleted_at"] is None or type(obj["deleted_at"]) is int):
        fields.append("삭제 시각: " + _time(obj["deleted_at"]))
    if "deleted_by" in obj:
        fields.append("삭제 관리자 ID: " + _id(obj["deleted_by"]))
    changed = obj.get("_changed_fields")
    if isinstance(changed, list):
        labels = [FIELD_LABELS[k] for k in FIELD_LABELS if k in changed]
        if labels:
            fields.append("변경 항목: " + ", ".join(labels))
    return " / ".join(fields) or "—"


def _employee_snapshot(raw):
    """Only canonical dates, enumerated statuses and allowlisted field names.

    Old v3 snapshots may still contain employee_code and position. Never render
    those values, or arbitrary strings/JSON from before this update.
    """
    obj = _object(raw)
    fields = []
    status = obj.get("status")
    if isinstance(status, str) and status in EMPLOYEE_STATUS_LABELS:
        fields.append("재직 상태: " + EMPLOYEE_STATUS_LABELS[status])
    workplace = obj.get("workplace_code")
    if isinstance(workplace, str) and workplace in WORKPLACES:
        fields.append("소속 지점: " + WORKPLACES[workplace])
    if "deleted_at" in obj:
        stamp = obj["deleted_at"]
        if stamp is None:
            fields.append("삭제 여부: 아니오")
        elif type(stamp) is int and stamp > 0:
            fields.append("삭제 여부: 예")
    for key in ("hired_on", "resigned_on"):
        if key not in obj:
            continue
        value = obj[key]
        if key == "resigned_on" and value is None:
            fields.append("퇴직일: —")
        elif isinstance(value, str):
            try:
                day = date.fromisoformat(value)
                if day.isoformat() == value:
                    fields.append(EMPLOYEE_FIELD_LABELS[key] + ": " + value)
            except ValueError:
                pass
    changed = obj.get("_changed_fields")
    if isinstance(changed, list):
        labels = [label for key, label in EMPLOYEE_FIELD_LABELS.items() if key in changed]
        if labels:
            fields.append("변경 항목: " + ", ".join(labels))
    return " / ".join(fields) or "—"


def _term_snapshot(raw):
    obj = _object(raw,max_chars=1_000_000)
    fields = []
    for key in ("effective_from", "effective_to"):
        value = obj.get(key)
        if key == "effective_to" and key in obj and value is None:
            fields.append(TERM_FIELD_LABELS[key] + ": 종료일 없음")
        elif isinstance(value, str):
            try:
                if date.fromisoformat(value).isoformat() == value:
                    fields.append(TERM_FIELD_LABELS[key] + ": " + value)
            except ValueError:
                pass
    schedule = obj.get("schedule_type")
    if isinstance(schedule, str) and schedule in ("FIXED", "VARIABLE"):
        fields.append("근무 유형: " + ("고정근무" if schedule == "FIXED" else "변동근무"))
    if type(obj.get("conditions_confirmed")) is int and obj["conditions_confirmed"] in (0, 1):
        fields.append("근무조건: " + ("확인" if obj["conditions_confirmed"] else "미확정"))
    if type(obj.get("hourly_wage_krw")) is int and 0 < obj["hourly_wage_krw"] < 2**63:
        fields.append(f"계약 시급: {obj['hourly_wage_krw']:,}원")
    for key, maximum in (("weekly_contract_seconds",144000), ("daily_scheduled_seconds",86400), ("daily_break_seconds",86399)):
        value = obj.get(key)
        if type(value) is int and 0 <= value <= maximum:
            h, r = divmod(value,3600)
            m, sec = divmod(r,60)
            fields.append(f"{TERM_FIELD_LABELS[key]}: {h:02d}:{m:02d}" + (f":{sec:02d}" if sec else ""))
        elif key in obj and value is None:
            fields.append(TERM_FIELD_LABELS[key] + ": 미지정")
    for key in ("weekly_contract_days", "normal_worker_days_per_week"):
        value = obj.get(key)
        if type(value) is int and 1 <= value <= 7:
            fields.append(f"{TERM_FIELD_LABELS[key]}: {value}일")
        elif key in obj and value is None:
            fields.append(TERM_FIELD_LABELS[key] + ": 미지정")
    for key in ("week_start_weekday","weekly_rest_weekday"):
        value = obj.get(key)
        if type(value) is int and 0 <= value <= 6:
            fields.append(TERM_FIELD_LABELS[key] + ": " + ("월","화","수","목","금","토","일")[value])
        elif key in obj and value is None:
            fields.append(TERM_FIELD_LABELS[key] + ": 미지정")
    if "work_weekday_mask" in obj:
        fields.append("정상 근무 요일: " + weekday_label(obj["work_weekday_mask"]))
    for key in ("work_start_minute","work_end_minute","break_start_minute","break_end_minute"):
        if key in obj:
            fields.append(TERM_FIELD_LABELS[key] + ": " + (clock_label(obj[key]) or "미지정"))
    templates=obj.get("weekday_templates")
    if isinstance(templates,list) and templates:
        for row in templates[:7]:
            if not isinstance(row,dict) or type(row.get("weekday")) is not int or not 0<=row["weekday"]<=6:
                continue
            a,b=clock_label(row.get("work_start_minute")),clock_label(row.get("work_end_minute"))
            c,d=clock_label(row.get("break_start_minute")),clock_label(row.get("break_end_minute"))
            if a and b:
                fields.append(f"요일별 시간표: {('월','화','수','목','금','토','일')[row['weekday']]} {a}~{b}" +
                              (f" (휴게 {c}~{d})" if c and d else " (휴게 없음)"))
    shifts = obj.get("variable_shifts")
    if isinstance(shifts,list):
        fields.append(f"날짜별 예정 근무: {len(shifts)}일")
        for row in shifts[:100]:
            if not isinstance(row,dict):
                continue
            try:
                day = date.fromisoformat(row.get("work_date"))
                if day.isoformat()!=row["work_date"]:
                    continue
            except (TypeError,ValueError):
                continue
            a,b = clock_label(row.get("work_start_minute")),clock_label(row.get("work_end_minute"))
            c,d = clock_label(row.get("break_start_minute")),clock_label(row.get("break_end_minute"))
            if a and b:
                fields.append(f"{day.isoformat()} {a}~{b}" + (f" (휴게 {c}~{d})" if c and d else ""))
        if len(shifts)>100:
            fields.append("이하 생략 (전체 변경 내역은 DB 감사 로그에 보존)")
    employee_id = _id(obj.get("employee_id"))
    if employee_id != "—":
        fields.append("직원 ID: " + employee_id)
    changed = obj.get("_changed_fields")
    if isinstance(changed, list):
        labels = [label for key,label in TERM_FIELD_LABELS.items() if key in changed]
        if labels:
            fields.append("변경 항목: " + ", ".join(labels))
    return " / ".join(fields) or "—"


def _card_snapshot(raw, accounts):
    """Allowlist enums, typed times and UUIDs. Never render raw UID, sticker or free text."""
    obj=_object(raw)
    fields=[]
    status=obj.get("status")
    if isinstance(status,str) and status in CARD_STATUS_LABELS:
        fields.append("카드 상태: "+CARD_STATUS_LABELS[status])
    for key,title in (("card_id","카드 ID"),("employee_id","직원 ID")):
        if key in obj:
            fields.append(title+": "+_id(obj[key]))
    for key,title in (("assigned_at","할당 시각"),("returned_at","회수 시각")):
        if key in obj:
            fields.append(title+": "+_time(obj[key]))
    for key,title in (("assigned_by","할당 관리자"),("returned_by","회수 관리자")):
        if key in obj:
            fields.append(title+": "+(_identity(obj[key],accounts) if isinstance(obj[key],str) else "—"))
    changed=obj.get("_changed_fields")
    labels={"card_number":"관리 번호 (값 비공개)","uid":"UID (값 비공개)",
            "status":"카드 상태","card_id":"카드 ID","employee_id":"직원 ID",
            "assigned_at":"할당 시각","returned_at":"회수 시각","assigned_by":"할당 관리자",
            "returned_by":"회수 관리자","return_reason":"회수 사유 (원문 비공개)"}
    if isinstance(changed,list):
        values=[v for k,v in labels.items() if k in changed]
        if values:
            fields.append("변경 항목: "+", ".join(values))
    return " / ".join(fields) or "—"


def _schedule_snapshot(raw):
    obj=_object(raw)
    fields=[]
    day=obj.get("work_date")
    try:
        if isinstance(day,str) and date.fromisoformat(day).isoformat()==day:
            fields.append("근무일: "+day)
    except ValueError:
        pass
    kind = obj.get("day_type")
    if isinstance(kind,str) and kind in ("OFF","CONTRACTED","EXTRA","HOLIDAY","WEEKLY_REST"):
        fields.append("일 구분: "+{"OFF":"지정 휴무","CONTRACTED":"정상 근무","EXTRA":"추가 근무",
                              "HOLIDAY":"휴일","WEEKLY_REST":"주휴일"}[kind])
    status=obj.get("status")
    if status in ("PLANNED","CANCELLED"):
        fields.append("상태: "+("예정" if status=="PLANNED" else "취소"))
    for key,title in (("start_at","출근 예정"),("end_at","퇴근 예정"),
                      ("break_start_at","휴게 시작"),("break_end_at","휴게 종료")):
        if type(obj.get(key)) is int:
            fields.append(title+": "+_time(obj[key]))
    if type(obj.get("planned_break_seconds")) is int and 0<=obj["planned_break_seconds"]<86400:
        fields.append(f"휴게: {obj['planned_break_seconds']//60}분")
    return " / ".join(fields) or "—"


def _successors(conn,branch,logs):
    keys=[r.target_id for r in logs if r.target_table=="work_schedule_substitutions"
          and r.reason=="SUBSTITUTION_REPLACE"]
    if not keys or schema_version(conn)<10:return {}
    marks=",".join("?" for _ in keys)
    return dict(conn.execute(f"""SELECT l.previous_substitution_id,l.substitution_id
        FROM work_schedule_substitutions l
        JOIN work_schedule_substitutions old ON old.substitution_id=l.previous_substitution_id
            AND old.original_schedule_id=l.original_schedule_id
        JOIN work_schedules o ON o.schedule_id=l.original_schedule_id
        JOIN work_schedules s ON s.schedule_id=l.replacement_schedule_id
        JOIN employees a ON a.employee_id=o.employee_id
        JOIN employees b ON b.employee_id=s.employee_id
        WHERE a.branch_id=? AND b.branch_id=? AND l.previous_substitution_id IN ({marks})""",
        (branch,branch,*keys)))


def _attendance_snapshot(raw):
    obj = _object(raw)
    if not obj:
        return "—"
    parts = []
    if "hourly_wage_krw" in obj and "wage_rule_id" in obj:
        return " · ".join(label+" "+str(obj[k]) for k,label in (
            ("revision","버전"),("effective_from","시작"),("effective_to","종료일 제외"),
            ("hourly_wage_krw","시급(원)"),("source_title","출처"),("verified_on","확인일"))
            if isinstance(obj.get(k),(str,int)))
    cfg = obj.get("tolerance_policy",obj)
    if isinstance(cfg,dict) and "early_in" in cfg:
        from app.services.attendance_tolerance import DIRECTIONS
        labels = {"version":"정책 버전","enabled":"허용 사용","auto_allocate":"자동 배분"}
        for key,title in DIRECTIONS.items():
            labels[key] = title+" 초"
            labels[key+"_on"] = title+" 사용"
        parts.extend(label+" "+str(cfg[k]) for k,label in labels.items() if type(cfg.get(k)) in (bool,int))
        for k,label in (("start_delta","출근 차이"),("end_delta","퇴근 차이"),
                        ("actual_net_seconds","실제 순근무"),("planned_net_seconds","예정 순근무")):
            if type(obj.get(k)) is int:
                parts.append(label+" "+str(obj[k])+"초")
    if "interval" in obj:
        from app.services.attendance_alert import MINUTES,SWITCHES
        return " · ".join(title+" "+str(obj[k]) for k,title in (MINUTES|SWITCHES).items()
                        if type(obj.get(k)) in (int,bool)) or "—"
    if obj.get("event_type") in ("MISSING_CHECK_IN","MISSING_CHECK_OUT","LATE_CHECK_IN","LONG_WORKING"):
        parts.extend([obj["event_type"],"구간 "+_time(obj.get("segment_start")),
                      "감지 "+_time(obj.get("detected_at")),"종료 "+_time(obj.get("resolved_at"))])
    for key in ("work_date","first","last","week_start","week_end"):
        day = obj.get(key)
        try:
            parts.append(("종료일 제외 " if key=="week_end" else "")+date.fromisoformat(day).isoformat())
        except (ValueError,TypeError):
            pass
    for key in ("status","attendance_status","kind","leave_type","resolution"):
        value = obj.get(key)
        if value in ("OPEN","COMPLETED","REVIEW","VOID","PENDING","APPROVED","CANCELLED","PAID_LEAVE",
                     "UNPAID","APPROVED_ABSENCE","OTHER","WORKED","ABSENT","APPROVED_LEAVE","NOT_REQUIRED",
                     "LINKED","IGNORED","REOPENED","NOTE"):
            parts.append(value)
    for key,title in (("check_in_at","출근"),("check_out_at","퇴근"),("confirmed_at","확정"),("revoked_at","해제")):
        if key in obj:
            parts.append(title+" "+_time(obj[key]))
    for key,title in (("late_seconds","지각 초"),("early_leave_seconds","조퇴 초"),("revision","버전"),
                      ("counts_as_attended","출근 인정"),("no_break_confirmed","휴게 없음"),("counts","출근 인정")):
        if type(obj.get(key)) is int:
            parts.append(title+" "+str(obj[key]))
    for key in ("breaks","allocations"):
        rows=obj.get(key)
        if isinstance(rows,list):
            parts.append(("휴게 " if key=="breaks" else "배분 ")+str(len(rows))+"건")
            for r in rows[:20]:
                if isinstance(r,dict):
                    k=r.get("kind")
                    name=k if k in ("NORMAL","EXTRA","SUBSTITUTE") else "휴게"
                    rest=r.get("rest",r.get("duration_seconds"))
                    parts.append(name+" "+_time(r.get("start",r.get("start_at")))+" ~ "+
                        _time(r.get("end",r.get("end_at")))+(f" ({rest}초)" if type(rest) is int else ""))
    summary=obj.get("summary")
    if isinstance(summary,dict) and type(summary.get("seconds")) is int:
        parts.append(f"배분 합계 {summary['seconds']}초")
    return " · ".join(parts) or "—"


def _project(log, accounts, successors=None):
    actor = "SYSTEM (시스템)" if log.actor_type == "SYSTEM" else _identity(log.admin_id, accounts)
    event, status = EVENTS.get(log.action, ("기타 이벤트", "warning"))
    if log.target_table == "employees":
        target_id = _id(log.target_id)
        target = "직원 " + target_id[:8] + "…" if target_id != "—" else "직원 (ID 비공개)"
        event, status = {"CREATE": ("직원 등록", "success"),
                         "UPDATE": ("직원 정보 변경", "warning")}.get(
                             log.action, ("기타 이벤트", "warning"))
        reason = EMPLOYEE_REASONS.get(log.reason, "등록되지 않은 사유 (원문 비공개)")
        if reason == "직원 논리적 삭제":
            event, status = "직원 삭제", "warning"
    elif log.target_table == "employment_terms":
        target_id = _id(log.target_id)
        target = "계약 " + target_id[:8] + "…" if target_id != "—" else "근로계약"
        event, status = {"CREATE": ("계약 등록", "success"), "UPDATE": ("계약 변경", "warning")}.get(
            log.action, ("기타 이벤트", "warning"))
        reason = TERM_REASONS.get(log.reason, "등록되지 않은 사유 (원문 비공개)")
        if reason in ("근로계약 갱신", "근로계약 조건 변경"):
            event = reason
    elif log.target_table in ATTENDANCE_TABLES or (log.target_table=="work_day_status" and
          (log.action in ("CONFIRM","REVOKE") or "observed_late_seconds" in _object(log.after_json))):
        target=CATEGORIES[log.target_table]+" "+_id(log.target_id)
        event={"CREATE":"등록","UPDATE":"변경"}.get(log.action,event)
        reason="처리 사유 기록됨 (원문 비공개)" if log.reason else "—"
    elif log.target_table in ("work_schedules","work_day_status"):
        target_id=_id(log.target_id)
        target=("일별 근태 " if log.target_table=="work_day_status" else "근무 일정 ")+(target_id[:8]+"…" if target_id!="—" else "")
        allowed={"계약 일정 동기화: 기존 일정 취소":"일정 취소","계약 일정 동기화: 정상 근무 생성":"일정 생성"}
        allowed.update({k:v[0]+" · 일정" for k,v in SUB_EVENTS.items()})
        event=allowed.get(log.reason,"기타 일정 변경")
        status="success" if log.action=="CREATE" else "warning"
        reason=allowed.get(log.reason,"등록되지 않은 사유 (원문 비공개)")
        label, sep, note = (log.reason or "").partition(" | ")
        if label.startswith("일정 복원 ") and _id(label[6:])!="—":
            label="일정 복원"
        if sep and label in ("일정 추가","일정 수정","일정 취소","일정 복원","휴무 지정","휴무 해제","휴무 지정 취소분"):
            event,reason=label,_text(note,300)
    elif log.target_table == "work_schedule_substitutions":
        event,status = SUB_EVENTS.get(log.reason, ("대타 이력","warning"))
        target = "대타 연결 " + _id(log.target_id)[:8]
        reason = "상세 사유 비공개"
    elif log.target_table in CARD_TABLES:
        target_id = _id(log.target_id)
        target = ("카드 " if log.target_table=="rfid_cards" else "할당 ") + (
            target_id[:8]+"…" if target_id!="—" else "(ID 비공개)")
        event,status=CARD_EVENTS.get(log.reason,("기타 카드 이벤트","warning"))
        reason=CARD_EVENTS[log.reason][0] if log.reason in CARD_EVENTS else "등록되지 않은 사유 (원문 비공개)"
    else:
        target = _identity(log.target_id, accounts)
        reason = REASONS.get(log.reason, "등록되지 않은 사유 (원문 비공개)")
    if log.target_table=="minimum_wages":
        reason=log.reason or "—"
    detail = [
        f"발생 시각: {_time(log.created_at)} KST",
        f"유형: {CATEGORIES[log.target_table]} / {event}",
        f"수행자: {actor} | 대상: {target}",
        f"처리 사유: {reason}",
        f"감사 ID: {_id(log.audit_id)} | 대상 ID: {_id(log.target_id)}",
    ]
    if log.target_table == "admin_auth":
        obj = _object(log.after_json)
        if obj.get("source") == "LOGIN":
            detail.append("시도 유형: 로그인")
        elif obj.get("source") == "PASSWORD_CHANGE":
            detail.append("시도 유형: 비밀번호 변경")
        if type(obj.get("failures")) is int and 0 <= obj["failures"] <= 1000000:
            detail.append(f"실패 횟수: {obj['failures']}")
        if type(obj.get("locked_until")) is int and obj["locked_until"] > 0:
            detail.append("잠금 해제 예정: " + _time(obj["locked_until"]) + " KST")
        if _id(obj.get("session_id")) != "—":
            detail.append("세션 추적 ID (인증 토큰 아님): " + _id(obj["session_id"]))
    elif log.target_table == "employees":
        detail.extend(("변경 전: " + _employee_snapshot(log.before_json),
                       "변경 후: " + _employee_snapshot(log.after_json)))
    elif log.target_table == "employment_terms":
        detail.extend(("변경 전: " + _term_snapshot(log.before_json),
                       "변경 후: " + _term_snapshot(log.after_json)))
    elif log.target_table in ATTENDANCE_TABLES or (log.target_table=="work_day_status" and
          (log.action in ("CONFIRM","REVOKE") or "observed_late_seconds" in _object(log.after_json))):
        detail.extend(("변경 전: "+_attendance_snapshot(log.before_json),
                       "변경 후: "+_attendance_snapshot(log.after_json)))
    elif log.target_table in ("work_schedules","work_day_status"):
        detail.extend(("변경 전: "+_schedule_snapshot(log.before_json),
                       "변경 후: "+_schedule_snapshot(log.after_json)))
    elif log.target_table == "work_schedule_substitutions":
        for title, raw in (("변경 전",log.before_json),("변경 후",log.after_json)):
            obj = _object(raw)
            code = obj.get("workplace_code")
            site = WORKPLACES.get(code,"미지정") if isinstance(code,str) else "미지정"
            state = "예정" if obj.get("status")=="ACTIVE" else "취소" if obj.get("status")=="CANCELLED" else "—"
            detail.append(f"{title} · {state} / {site}" if obj else title+" · —")
        obj = _object(log.after_json)
        successor=_id((successors or {}).get(log.target_id))
        if successor!="—":detail.append("교체 후 연결 "+successor)
        detail.extend(("원래 일정 "+_id(obj.get("original_schedule_id")),
                       "대타 일정 "+_id(obj.get("replacement_schedule_id")),
                       "이전 연결 "+_id(obj.get("previous_substitution_id"))))
    elif log.target_table in CARD_TABLES:
        detail.extend(("변경 전: "+_card_snapshot(log.before_json,accounts),
                       "변경 후: "+_card_snapshot(log.after_json,accounts),
                       "카드 UID·관리 번호 및 직접 입력 사유는 비공개입니다."))
    else:
        detail.extend(("변경 전: " + _account_snapshot(log.before_json),
                       "변경 후: " + _account_snapshot(log.after_json)))
    return AuditViewRow(log.audit_id, _time(log.created_at), CATEGORIES[log.target_table],
                        event, status, actor, target, reason, "\n".join(detail))


class AdminAuditQueryService:
    def __init__(self, access: AdminSessionAccess):
        if not isinstance(access, AdminSessionAccess):
            raise SessionRequired("관리자 로그인이 필요합니다.")
        self._access = access

    def require_access(self):
        session = self._access.require_session()
        if session.role != SUPER_ADMIN:
            raise AdminPermissionDenied()
        return session

    def load(self, query: AuditQuery):
        session = self.require_access()
        if not isinstance(query, AuditQuery):
            raise AuditQueryError("조회 조건을 확인하세요.")
        filters = query.filters()
        try:
            # Use the same DB as the bound authentication service, not a
            # request-supplied DB or branch. Short, consistent read snapshot.
            with closing(get_connection(self._access.auth.db_path, read_only=True)) as conn:
                conn.execute("BEGIN")
                try:
                    if schema_version(conn) not in ROLE_SCHEMA_VERSIONS:
                        raise RuntimeError("v2 required")
                    if query.employee_id is not None:
                        # Also permits audit of a soft-deleted employee via a
                        # trusted caller, but never a different RFID DB branch.
                        if conn.execute("SELECT 1 FROM employees WHERE branch_id=? AND employee_id=?",
                                        (session.branch_id, query.employee_id)).fetchone() is None:
                            raise ValueError("Unknown employee audit scope")
                    audit = AuditService(conn, session.branch_id, AuditActor.admin(session.admin_id))
                    logs = audit.list_logs(**filters)
                    ids = [row.admin_id for row in logs]
                    ids.extend(row.target_id for row in logs if row.target_table in ("admin_auth", "admin_users"))
                    for row in logs:
                        if row.target_table in CARD_TABLES:
                            for raw in (row.before_json,row.after_json):
                                obj=_object(raw)
                                ids.extend(value for key in ("assigned_by","returned_by")
                                           if (value:=obj.get(key)) and isinstance(value,str)
                                           and len(value)<=128)
                    names={}
                    ids=list(dict.fromkeys(ids))
                    for i in range(0,len(ids),500):
                        names.update(audit.repo.account_labels(ids[i:i+500]))
                    successors=_successors(conn,session.branch_id,logs[:PAGE_SIZE])
                    rows = tuple(_project(row, names, successors) for row in logs[:PAGE_SIZE])
                finally:
                    conn.rollback()
        except (sqlite3.Error, OSError, RuntimeError, ValueError, TypeError, OverflowError):
            raise AuditQueryUnavailable() from None
        if self.require_access() is not session:
            raise SessionRequired("관리자 세션이 변경되었습니다. 다시 로그인하세요.")
        return AuditViewPage(rows, query.page, len(logs) > PAGE_SIZE)
