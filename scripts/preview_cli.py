"""Read-only, synthetic UI demonstration; never opens a DB or plays sound."""
from datetime import datetime
import sys

from app.cli.output_handler import format_result, show_banner
from app.cli.rich_output import create_presentation
from app.infrastructure.system_clock import KST
from app.models.attendance_result import AttendanceResult


def render_demo(presentation=None, emit=print):
    note = "UI 미리보기 | 가상 데이터 · DB 미연결 · 기록 및 소리 없음"
    device = {"branch_code": "TEST-BR-001", "device_code": "TEST-DEV-001"}
    if presentation is None:
        emit(note)
        show_banner(device, "HID", emit, sound=True, backup_state="STARTED")
    else:
        presentation.show_notice(note, level="warning")
        presentation.show_banner(device, "HID", sound=True, clock_hold=False, backup_state="STARTED")

    base = int(datetime(2026, 12, 22, 9, 0, tzinfo=KST).timestamp())
    rows = [
        ("CHECK_IN", 0, "김민수", None),
        ("CHECK_IN", 15, "박철수", None),
        ("DUPLICATE", 16, "박철수", "RECENT_TRANSITION"),
        ("INACTIVE", 30, None, "CARD_UNASSIGNED"),
        ("UNREGISTERED", 34, None, "CARD_NOT_FOUND"),
        ("REVIEW", 36, None, "CLOCK_DRIFT"),
        ("INVALID", 42, None, "INVALID_UID_FORMAT"),
        ("CHECK_OUT", 32400, "김민수", None),
    ]
    for outcome, offset, name, reason in rows:
        result = AttendanceResult("demo", outcome, base + offset, reason=reason,
                                  employee_name=name, clock_quality="SUSPECT" if outcome == "REVIEW" else "LOCAL")
        if presentation is None:
            emit(format_result(result))
        else:
            presentation.show_result(result)
    if presentation is None:
        emit("미리보기 종료")
    else:
        presentation.show_notice("미리보기 종료")


def main():
    try:
        presentation = create_presentation()
    except (ImportError, OSError, RuntimeError, ValueError):
        print("Rich 화면 사용 불가: 일반 텍스트로 미리보기합니다.", file=sys.stderr)
        presentation = None
    render_demo(presentation)


if __name__ == "__main__":
    main()
