"""Typed ordering for roster snapshots; never sort formatted currency/time text."""
from app.models.employee import WORKPLACES
from app.models.rfid_card import CARD_STATUS_LABELS

SORT_COLUMNS = ("code", "name", "phone", "position", "workplace", "status",
                "card_number", "card_uid", "card_status", "wage", "contract_status", "contract_start", "contract_end",
                "schedule_type", "weekly", "work_hours", "break_hours",
                "daily", "hired_on", "resigned_on")


def sort_value(item, key):
    e, t = item.employee, item.current
    def folded(value):
        return value.casefold() if value else None
    identity = {
        "code": folded(e.employee_code), "name": folded(e.name),
        "phone": folded(e.phone), "position": folded(e.position),
        "workplace": folded(WORKPLACES.get(e.workplace_code)),
        "status": {"ACTIVE": "재직", "INACTIVE": "휴직", "RESIGNED": "퇴직"}.get(e.status),
        "hired_on": e.hired_on, "resigned_on": e.resigned_on,
        "card_number": folded(item.card.card_number) if item.card else None,
        "card_uid": folded(item.card.masked_uid) if item.card else None,
        "card_status": CARD_STATUS_LABELS.get(item.card.status) if item.card else None,
        "contract_status": "검토 필요" if item.review_required else ("현재 적용" if t else "현재 적용 없음"),
    }
    if key in identity:
        return identity[key]
    if t is None:
        return None
    confirmed = t.conditions_confirmed == 1
    templates=t.effective_weekday_templates
    work=tuple((x.weekday,x.work_start_minute,x.work_end_minute) for x in templates) or None
    breaks=tuple((x.weekday,x.break_start_minute,x.break_end_minute) for x in templates
                 if x.break_start_minute is not None) or None
    # Per-day durations have no single scalar; sort by the tuple in weekday order.
    daily=tuple(x.net_seconds for x in templates) if templates else (
        (t.daily_net_seconds,) if t.daily_net_seconds is not None else None)
    return {
        "wage": t.hourly_wage_krw,
        "contract_start": t.effective_from,
        # Exclusive end preserves chronological ordering; open-ended = missing.
        "contract_end": t.effective_to,
        "schedule_type": {"FIXED": "고정근무", "VARIABLE": "변동근무"}.get(t.schedule_type) if confirmed else None,
        "weekly": t.weekly_contract_seconds if t.weekly_conditions_ready else None,
        "work_hours": work,
        "break_hours": breaks,
        "daily": daily if confirmed else None,
    }[key]


def order_items(items, key, descending):
    """Missing/unknown values last in either direction, stable employee tie-break."""
    baseline = sorted(items, key=lambda i: (i.employee.employee_code.casefold(), i.employee.employee_id))
    pairs = [(sort_value(i, key), i) for i in baseline]
    known = [(value, item) for value, item in pairs if value is not None]
    unknown = [item for value, item in pairs if value is None]
    known.sort(key=lambda pair: pair[0], reverse=descending)
    return [item for _, item in known] + unknown


def employee_pages(repo, branch, filters, *, limit, offset, all_matches):
    """Use bounded queries within the caller's single read snapshot."""
    if not all_matches:
        yield repo.search(branch, **filters, limit=limit, offset=offset)
        return
    cursor = 0
    while True:
        page = repo.search(branch, **filters, limit=500, offset=cursor)
        yield page
        cursor += len(page.items)
        if not page.items or cursor >= page.total:
            return
