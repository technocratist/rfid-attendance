"""Contract-level uniform fixed work schedule; times are minutes from work date."""
SCHEDULE_DETAIL_FIELDS = (
    "work_weekday_mask", "work_start_minute", "work_end_minute",
    "break_start_minute", "break_end_minute",
)
WEEKDAYS = ("월", "화", "수", "목", "금", "토", "일")


def weekday_label(mask):
    if type(mask) is not int or not 1 <= mask <= 127:
        return "요일 미등록"
    days = [name for i, name in enumerate(WEEKDAYS) if mask & (1 << i)]
    return f"{len(days)}일 · " + " / ".join(days)


def clock_label(value, *, annotate=True):
    if type(value) is not int or not 0 <= value < 2880:
        return ""
    day, minute = divmod(value, 1440)
    h, m = divmod(minute, 60)
    return ("익일 " if day and annotate else "") + f"{h:02d}:{m:02d}"
