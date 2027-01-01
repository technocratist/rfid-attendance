"""STEP 21 PART 3 — sanitized RFID event presentation and filter policy."""
from dataclasses import replace
from datetime import date
from app.gui.components.table import TableColumn
from app.gui.components.date_picker import MAX_DATE
from app.gui.styles import SUCCESS, DANGER, DANGER_LIGHT, NOTE, NOTE_INK
from app.gui.attendance_table import WORKPLACE_FILTERS, PAGE_SIZE
from app.models.attendance_query import AttendanceEventCriteria, AttendanceQueryValidationError
from app.services.attendance_query_policy import validate_events, REASON_CODES, EVENT_SORTS, timestamp_text

OUTCOMES = {
    "CHECK_IN":"출근", "CHECK_OUT":"퇴근", "DUPLICATE":"중복 태그",
    "UNREGISTERED":"미등록 카드", "INACTIVE":"사용 불가",
    "REVIEW":"검토 필요", "INVALID":"잘못된 입력",
}
OUTCOME_FILTERS = {"전체 예외":(None,False), "전체 이벤트":(None,True),
                   **{label:(code,code in ("CHECK_IN","CHECK_OUT")) for code,label in OUTCOMES.items()}}
REASON_LABELS = {
    "INVALID_UID":"잘못된 UID", "INVALID_UID_FORMAT":"UID 형식 오류",
    "MANUAL_TEST_ONLY":"수동 테스트", "DEVICE_INACTIVE":"비활성 단말기",
    "INTERRUPTED_FRAME":"입력 중단", "UID_FRAME_TIMEOUT":"입력 시간 초과",
    "INTENT_CHANGED":"입력 의도 변경", "UID_TOO_LONG":"UID 길이 초과",
    "CARD_NOT_FOUND":"미등록 카드", "CARD_DISABLED":"비활성 카드",
    "CARD_LOST":"분실 카드", "CARD_DAMAGED":"파손 카드", "CARD_DEFECTIVE":"불량 카드",
    "CARD_RETIRED":"폐기 카드", "CARD_UNASSIGNED":"미할당 카드",
    "BEFORE_ASSIGNMENT":"할당 이전 태그", "EMPLOYEE_INACTIVE":"비활성 직원",
    "OUTSIDE_EMPLOYMENT":"재직 기간 외 태그", "RECENT_TRANSITION":"중복 태그",
    "CLOCK_REVERSED":"시각 역전", "CLOCK_REVERSED_DB":"DB 기준 시각 역전",
    "MONOTONIC_REVERSED":"경과 시간 역전", "CLOCK_DRIFT":"시각 편차",
    "SESSION_REQUIRES_REVIEW":"근무 기록 검토 필요", "ALREADY_CHECKED_IN":"중복 출근",
    "BEFORE_PREVIOUS_END":"이전 근무 종료 전", "NO_OPEN_SESSION":"출근 없는 퇴근",
    "PREVIOUS_CHECKOUT_MISSING":"이전 근무 퇴근 누락",
    "SHIFT_DIRECTION_UNCLEAR":"출퇴근 구분 검토 필요",
    "ATTENDANCE_PERIOD_LOCKED":"근태·급여 확정 기간",
    "OTHER_REVIEW_REASON":"기타 사유 (상세 비공개)",
}
REASON_FILTERS = {"전체":None, **{REASON_LABELS.get(code,code):code for code in sorted(REASON_CODES)}}
CLOCKS = {"LOCAL":"로컬 (외부 미검증)", "SUSPECT":"시각 이상 의심", "VERIFIED":"검증됨"}
CLOCK_FILTERS = {"전체":None, **{text:code for code,text in CLOCKS.items()}}
SOURCES = {"HID":"RFID 리더기", "MANUAL_TEST":"수동 테스트"}
SOURCE_FILTERS = {"전체":None, **{text:code for code,text in SOURCES.items()}}
REVIEW_FILTERS = {"전체":None, "이력 있음":True, "이력 없음":False}
RESOLUTIONS = {"LINKED":"연결", "IGNORED":"무시", "REOPENED":"재검토", "NOTE":"메모"}
EVENT_COLUMNS = (
    TableColumn("tagged_at","태그 시각 (KST)",158,130,stretch=False),
    TableColumn("outcome","처리 결과",106,82,stretch=False),
    TableColumn("reason","실패 / 처리 사유",177,100,stretch=False),
    TableColumn("employee_name","직원",110,75,stretch=False),
    TableColumn("employee_code","사번",77,60,stretch=False),
    TableColumn("uid","카드 UID",101,80,stretch=False),
    TableColumn("device_code","단말기",112,76,stretch=False),
    TableColumn("clock_quality","시각 신뢰 상태",145,100,stretch=False),
    TableColumn("review_history_count","검토 이력",93,73,anchor="e",stretch=False),
    TableColumn("input_source","입력 유형",105,77,stretch=False),
)
EVENT_COLORS = {
    "CHECK_IN":(SUCCESS,"#EDF9F1"), "CHECK_OUT":(SUCCESS,"#EDF9F1"),
    "DUPLICATE":(NOTE_INK,NOTE), "UNREGISTERED":(DANGER,DANGER_LIGHT),
    "INACTIVE":(DANGER,DANGER_LIGHT), "REVIEW":(NOTE_INK,NOTE),
    "INVALID":(DANGER,DANGER_LIGHT), "SUSPECT":(DANGER,DANGER_LIGHT),
}
SORTABLE_EVENTS = frozenset(c.key for c in EVENT_COLUMNS if c.key in EVENT_SORTS)


def event_criteria(*, keyword, workplace, outcome, reason, clock, source, review,
                   start, end, record_id=None, employee_id=None, sort_by="tagged_at", descending=True,
                   limit=PAGE_SIZE, today):
    options = ((WORKPLACE_FILTERS,workplace,"workplace_code"),
               (OUTCOME_FILTERS,outcome,"outcome"),(REASON_FILTERS,reason,"reason"),
               (CLOCK_FILTERS,clock,"clock_quality"),(SOURCE_FILTERS,source,"input_source"),
               (REVIEW_FILTERS,review,"has_review"))
    for mapping,value,field in options:
        if value not in mapping:
            raise AttendanceQueryValidationError(field,"유효한 이벤트 조회 조건을 선택하세요.")
    code,include = OUTCOME_FILTERS[outcome]
    q = validate_events(AttendanceEventCriteria(
        employee_id=employee_id, keyword=keyword, workplace_code=WORKPLACE_FILTERS[workplace], outcome=code,
        reason=REASON_FILTERS[reason],clock_quality=CLOCK_FILTERS[clock],
        input_source=SOURCE_FILTERS[source],has_review=REVIEW_FILTERS[review],include_success=include,
        start_date=start or None,end_date=end or None,record_id=record_id,
        sort_by=sort_by,descending=descending,limit=limit))
    for field in ("start_date","end_date"):
        val=getattr(q,field)
        if val is not None and date.fromisoformat(val)>min(today,MAX_DATE):
            raise AttendanceQueryValidationError(field,"미래 날짜는 선택할 수 없습니다.")
    return q


def sort_events(query,key):
    if key not in SORTABLE_EVENTS:
        raise ValueError("Unsupported event sort")
    return replace(query,sort_by=key,descending=not query.descending if key==query.sort_by else False,offset=0)


def reason_text(reason):
    if reason is None:
        return "—"
    return " / ".join(REASON_LABELS.get(code,"기타 사유 (상세 비공개)") for code in reason.split(";"))


def event_tag(row):
    return "SUSPECT" if row.clock_quality=="SUSPECT" else row.outcome


def event_values(row):
    employee = row.employee_name or "미확인"
    if row.employee_deleted:
        employee += " (삭제)"
    return (row.tagged_text,OUTCOMES[row.outcome],reason_text(row.reason),employee,
            row.employee_code or "—",row.uid_masked,row.device_code,
            CLOCKS[row.clock_quality],f"{row.review_history_count:,}건",SOURCES[row.input_source])


def safe_detail_text(detail):
    """Display only masked DTO fields, even if a privileged result was supplied."""
    ev=detail.event
    lines=[
        f"이벤트 UUID: {ev.event_id}",
        f"카드 UID: {ev.uid_masked}",
        f"태그 시각 (KST): {ev.tagged_text}",
        f"DB 저장 시각 (KST): {timestamp_text(ev.created_at)}",
        f"지점 / 단말기: {ev.branch_code} / {ev.device_code} · {ev.device_name}",
        f"입력 유형: {SOURCES[ev.input_source]} ({ev.input_source})",
        f"처리 결과: {OUTCOMES[ev.outcome]} ({ev.outcome})",
        f"처리 사유: {reason_text(ev.reason)}" + (f" [{ev.reason}]" if ev.reason else ""),
        f"시각 신뢰 상태: {CLOCKS[ev.clock_quality]} ({ev.clock_quality})",
        f"태그 당시 직원: {ev.employee_name or '미확인'} / {ev.employee_code or '—'}",
        f"당시 카드 할당 UUID: {ev.assignment_id or '—'}",
        f"직접 출퇴근 기록 UUID: {ev.record_id or '—'}",
        "",
        f"연결된 근태 기록 ({len(detail.linked_record_ids):,}건)",
    ]
    if not detail.linked_record_ids:
        lines.append("명시적으로 연결된 근태 기록 없음")
    for row in detail.related_records:
        lines.append(f"• {row.work_date} · {row.employee_name} ({row.employee_code}) · {row.status_label}")
        lines.append(f"  출근 {row.check_in_text} / 퇴근 {row.check_out_text} / 순근무 {row.worked_text}")
        lines.append(f"  확정: {'예' if row.confirmed else '아니오'} · UUID: {row.record_id}")
    if len(detail.related_records)<len(detail.linked_record_ids):
        lines.append("연결 기록은 화면에 최대 100건 표시합니다.")
    lines.extend(("",f"관리자 검토 이력 ({ev.review_history_count:,}건)"))
    if not detail.review_history:
        lines.append("저장된 검토 이력 없음")
    for review in detail.review_history:
        lines.append(f"• {review.created_text} · {RESOLUTIONS.get(review.resolution,'기타')} · 근태 UUID: {review.record_id or '—'}")
    if len(detail.review_history)<ev.review_history_count:
        lines.append("최근 검토 이력 최대 100건 표시")
    lines.append("검토 이력 건수는 검토 완료 여부를 의미하지 않습니다.")
    # Defend the widget against embedded control characters in legacy DB text.
    return "\n".join("".join(c if c.isprintable() else " " for c in line) for line in lines)


def raw_preview(value):
    """Preserve leading zeroes/whitespace and escape control characters.

    Normal UID length <=128; exceptionally long invalid input is bounded for GUI.
    Return only to the temporary privileged label, never logs or list cache.
    """
    if value is None:
        return "—"
    return repr(value[:256])+(" … (256자까지만 표시)" if len(value)>256 else "")


def privileged_uid_text(detail):
    if not detail.uid_revealed:
        return None
    return f"원본 입력: {raw_preview(detail.raw_uid)}\n정규화 UID: {raw_preview(detail.normalized_uid)}"
