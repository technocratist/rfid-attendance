"""Calendar math shared by both admin calendar screens and existing editor."""
from calendar import Calendar, monthrange
from datetime import date
from app.models.calendar_query import CalendarQueryValidationError


def month_bounds(year, month):
    if type(year) is not int or type(month) is not int or not 1970 <= year <= 9998 or not 1 <= month <= 12:
        raise CalendarQueryValidationError("조회 연월은 1970년 1월~9998년 12월 범위여야 합니다.")
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def month_cells(year, month, firstweekday=6):
    month_bounds(year, month)
    if type(firstweekday) is not int or not 0 <= firstweekday <= 6:
        raise CalendarQueryValidationError("시작 요일은 월요일(0)~일요일(6)이어야 합니다.")
    weeks = Calendar(firstweekday=firstweekday).monthdayscalendar(year, month)
    cells = tuple(n for week in weeks for n in week)
    return cells + (0,) * (42 - len(cells))
