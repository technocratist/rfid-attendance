"""Formatting and sample values for STEP 17.7; no database or Tk access."""
from datetime import datetime
import time

from app.infrastructure.system_clock import KST, local_datetime
from app.gui.styles import SUCCESS, DANGER, NOTE_INK
from app.services.system_status_service import SystemStatus, SCHEMA_VERSION
from app.database.schema_versions import SUPPORTED_SCHEMA_VERSIONS


def clock_text(epoch):
    return local_datetime(epoch).strftime("%Y-%m-%d %H:%M:%S KST")


def db_display(status):
    if status.db_state == "CONNECTED":
        return "연결 정상", SUCCESS
    if status.db_state == "SCHEMA_MISMATCH":
        return "연결됨 · 버전 불일치", NOTE_INK
    return "연결 오류", DANGER


def schema_text(status):
    return "확인 불가" if status.schema_version is None else f"v{status.schema_version} (지원 " + "/".join(f"v{v}" for v in sorted(SUPPORTED_SCHEMA_VERSIONS)) + ")"


def backup_display(status):
    return {
        "AVAILABLE": ("완료 백업 확인", SUCCESS),
        "NONE": ("완료 백업 없음", NOTE_INK),
        "WARNING": ("백업 확인 필요", NOTE_INK),
        "ERROR": ("조회 오류", DANGER),
    }[status.backup_state]


def backup_time(status):
    if status.last_backup_at is None:
        return "없음" if status.backup_state == "NONE" else "확인 불가"
    return status.last_backup_at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def footer_display(status):
    db, color = db_display(status)
    backup, backup_color = backup_display(status)
    version = "v?" if status.schema_version is None else f"v{status.schema_version}"
    if color != DANGER:
        color = DANGER if backup_color == DANGER else (
            NOTE_INK if NOTE_INK in (color, backup_color) else SUCCESS)
    return f"{local_datetime(status.checked_at):%H:%M} 점검 · DB {db} · {version} · {backup}", color


def sample_status():
    now = int(time.time())
    return SystemStatus(now, "CONNECTED", SCHEMA_VERSION, "AVAILABLE",
                        datetime.fromtimestamp(now - 1800, KST))
