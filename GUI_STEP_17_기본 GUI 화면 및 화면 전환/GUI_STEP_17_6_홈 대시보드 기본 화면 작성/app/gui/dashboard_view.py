"""Presentation contract for the dashboard, independent of Tk and DB."""
from dataclasses import dataclass
import time

from app.models.dashboard import DashboardSummary
from app.gui.styles import INK, BLUE, SUCCESS, NOTE_INK


@dataclass(frozen=True)
class MetricSpec:
    key: str
    title: str
    unit: str
    description: str
    color: str


METRICS = (
    MetricSpec("total_employees", "전체 직원 수", "명", "등록 전체 (퇴사·비활성 포함)", INK),
    MetricSpec("check_in_today", "금일 출근 인원", "명", "오늘 출근 기록 · 직원별 1명", BLUE),
    MetricSpec("check_out_today", "금일 퇴근 인원", "명", "오늘 퇴근 기록 · 직원별 1명", BLUE),
    MetricSpec("working_now", "현재 근무 인원", "명", "기준시간 이내 미퇴근 기록", SUCCESS),
    MetricSpec("review_needed", "검토 필요 기록", "건", "근무·예외 이벤트 검토 후보", NOTE_INK),
)


def metric_text(summary, spec):
    if summary is None:
        return "—"
    return f"{getattr(summary, spec.key):,}{spec.unit}"


def metric_detail(summary, spec):
    if summary is not None and spec.key == "total_employees":
        return f"활성 재직 {summary.active_employees:,}명 · 전체 등록 기준"
    if summary is not None and spec.key == "review_needed":
        return (f"검토 기록 {summary.review_records:,} · 비정상 미퇴근 {summary.abnormal_open_records:,}"
                f" · 미검토 태그 {summary.unreviewed_events:,}건")
    return spec.description


def sample_summary(now=None):
    """Example numbers only. Never called from production page creation."""
    return DashboardSummary("DEMO", "가상 지점", int(time.time() if now is None else now),
                            24, 21, 12, 4, 8, 2, 1, 2)
