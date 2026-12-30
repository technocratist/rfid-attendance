"""Validate and calculate contract schedule details without Tkinter or SQL."""
import re
from app.models.contract_schedule import SCHEDULE_DETAIL_FIELDS
from app.models.employment_term import EmploymentTermValidationError


def _error(field, message):
    raise EmploymentTermValidationError(field, message)


def parse_clock(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value.strip()):
        _error(field, "시각을 HH:MM 형식으로 입력하세요. (00:00~23:59)")
    h, m = map(int, value.split(":"))
    return h * 60 + m


def fixed_totals(mask, start, end, break_start=None, break_end=None):
    if type(mask) is not int or not 1 <= mask <= 127:
        _error("work_weekday_mask", "정상 근무 요일을 한 개 이상 선택하세요.")
    if type(start) is not int or not 0 <= start < 1440:
        _error("work_start_minute", "출근 예정 시각을 확인하세요.")
    if type(end) is not int or not start < end < start + 1440:
        _error("work_end_minute", "근무시간은 0시간보다 길고 24시간보다 짧아야 합니다.")
    if (break_start is None) != (break_end is None):
        _error("break_end_minute", "휴게 시작·종료 시각을 모두 입력하세요.")
    if break_start is not None:
        if type(break_start) is not int or not start <= break_start < end:
            _error("break_start_minute", "휴게 시작 시각은 근무시간 안에 있어야 합니다.")
        if type(break_end) is not int or not break_start < break_end <= end:
            _error("break_end_minute", "휴게 종료 시각은 휴게 시작 후 근무 종료 이전이어야 합니다.")
    gross = (end - start) * 60
    breaks = 0 if break_start is None else (break_end - break_start) * 60
    if breaks >= gross:
        _error("break_end_minute", "휴게시간은 전체 근무시간보다 짧아야 합니다.")
    days = mask.bit_count()
    weekly = (gross - breaks) * days
    if weekly > 144000:
        _error("weekly_contract_seconds", "주 소정근로시간은 기존 계약 기준인 40시간을 초과할 수 없습니다.")
    return dict(daily_scheduled_seconds=gross, daily_break_seconds=breaks,
                weekly_contract_days=days, weekly_contract_seconds=weekly)


def parse_fixed_schedule(mask, start_text, end_text, break_start_text="", break_end_text=""):
    start = parse_clock(start_text, "work_start_minute")
    end = parse_clock(end_text, "work_end_minute")
    if end < start:
        end += 1440
    if not isinstance(break_start_text, str) or not isinstance(break_end_text, str):
        _error("break_start_minute", "휴게 시각을 HH:MM 형식으로 입력하세요.")
    bstart = None if not break_start_text.strip() else parse_clock(break_start_text, "break_start_minute")
    bend = None if not break_end_text.strip() else parse_clock(break_end_text, "break_end_minute")
    if bstart is not None and bstart < start:
        bstart += 1440
    if bend is not None and bstart is not None:
        if bend < bstart:
            bend += 1440
    return dict(zip(SCHEDULE_DETAIL_FIELDS, (mask, start, end, bstart, bend))) | fixed_totals(mask, start, end, bstart, bend)


def validate_schedule_details(data):
    values = tuple(getattr(data, key) for key in SCHEDULE_DETAIL_FIELDS)
    if all(value is None for value in values):
        return
    if data.schedule_type != "FIXED" or data.conditions_confirmed != 1:
        _error("schedule_type", "요일별 시각은 확정된 고정근무에만 등록할 수 있습니다.")
    totals = fixed_totals(*values)
    for key, value in totals.items():
        if getattr(data, key) != value:
            _error(key, "요일 및 근무·휴게 시각으로 산정한 시간과 일치하지 않습니다.")
