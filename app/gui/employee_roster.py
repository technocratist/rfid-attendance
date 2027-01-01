"""STEP 19.15: Excel-like employee roster columns and pure cell projection.

No access, SQL, sorting or payroll logic here. Stable column keys match the
service sorting contract, and wider fixed defaults make horizontal
scrolling available without squeezing all Korean labels into narrow cells.
"""
from app.gui.components.table import TableColumn
from app.gui.employment_term_policy import (
    condition_label, daily_label, end_label, start_label, wage_label, weekly_label, weekday_ranges,
)
from app.models.contract_schedule import clock_label
from app.models.employee import WORKPLACES
from app.models.rfid_card import CARD_STATUS_LABELS

STATUSES = {"ACTIVE": "재직", "INACTIVE": "휴직 / 비활성", "RESIGNED": "퇴직"}
EMPTY = "—"


def _column(key, title, width, minimum=80, anchor="w"):
    # Native Treeview separator dragging still resizes non-stretch columns.
    return TableColumn(key, title, width, minimum, anchor, stretch=False)


COLUMNS = (
    _column("code", "사번", 95, 65),
    _column("name", "이름", 120),
    _column("phone", "전화번호", 150, 105),
    _column("position", "직책", 110),
    _column("workplace", "소속 지점", 205, 120),
    _column("status", "재직 상태", 115),
    _column("card_number", "카드 관리 번호", 125),
    _column("card_uid", "카드 UID (마스킹)", 145),
    _column("card_status", "카드 상태", 120),
    _column("wage", "계약 시급", 115, 85, "e"),
    _column("contract_status", "계약 적용 상태", 135, 95),
    _column("contract_start", "계약 시작일", 125, 95, "center"),
    _column("contract_end", "계약 마지막 날", 135, 100, "center"),
    _column("schedule_type", "근무 유형", 110),
    _column("weekly", "주 소정시간 / 일수·요일", 230, 150),
    _column("work_hours", "근무 시간", 170, 115),
    _column("break_hours", "휴게 구간", 170, 115),
    _column("daily", "일 순근무 / 휴게", 180, 125),
    _column("hired_on", "입사일", 120, 95, "center"),
    _column("resigned_on", "퇴직일", 120, 95, "center"),
)


def _clock_range(start, end):
    return f"{clock_label(start)} ~ {clock_label(end)}"


def row_values(item, *, contract_available=True):
    employee, term = item.employee, item.current
    if item.review_required:
        contract = (EMPTY, "검토 필요", *([EMPTY] * 7))
    elif term is None:
        contract = (EMPTY, "현재 적용 없음" if contract_available else "조회 불가", *([EMPTY] * 7))
    else:
        if term.weekday_templates:
            work,rest=weekday_ranges(term)
        elif term.has_schedule_details:
            work = _clock_range(term.work_start_minute, term.work_end_minute)
            rest = (_clock_range(term.break_start_minute, term.break_end_minute)
                    if term.break_start_minute is not None else "휴게 없음")
        elif term.conditions_confirmed == 1 and term.schedule_type == "VARIABLE":
            work, rest = ("날짜별 일정" if term.variable_shifts else "일정 미등록"), "날짜별 지정"
        else:
            work = rest = "미등록"
        contract = (wage_label(term.hourly_wage_krw), "현재 적용",
                    start_label(term.effective_from), end_label(term.effective_to),
                    condition_label(term), weekly_label(term), work, rest, daily_label(term))
    return (
        employee.employee_code, employee.name, employee.phone or EMPTY,
        employee.position or EMPTY, WORKPLACES.get(employee.workplace_code, "미지정"),
        STATUSES.get(employee.status, "확인 필요"),
        *((item.card.card_number, item.card.masked_uid, CARD_STATUS_LABELS.get(item.card.status,"확인 필요"))
          if item.card else (EMPTY, EMPTY, "미할당")),
        *contract, employee.hired_on, employee.resigned_on or EMPTY,
    )
