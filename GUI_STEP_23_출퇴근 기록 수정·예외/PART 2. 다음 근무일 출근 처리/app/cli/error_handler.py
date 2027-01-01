"""Classify failures and log sanitized diagnostics instead of raw exception text."""
from dataclasses import dataclass
import sqlite3
from uuid import UUID

from app.models.exceptions import ConfigurationError, SchemaVersionError

OUTCOMES = {"CHECK_IN", "CHECK_OUT", "DUPLICATE", "UNREGISTERED", "INACTIVE", "REVIEW", "INVALID"}
CLOCK_QUALITIES = {"LOCAL", "SUSPECT", "VERIFIED"}
REASONS = {
    "INVALID_UID", "INVALID_UID_FORMAT", "CLOCK_REVERSED", "CLOCK_REVERSED_DB",
    "CLOCK_DRIFT", "MONOTONIC_REVERSED", "BEFORE_PREVIOUS_END", "BEFORE_ASSIGNMENT",
    "MANUAL_TEST_ONLY", "DEVICE_INACTIVE", "CARD_NOT_FOUND", "CARD_UNASSIGNED",
    "CARD_DISABLED", "CARD_LOST", "CARD_DAMAGED", "CARD_DEFECTIVE", "CARD_RETIRED", "EMPLOYEE_INACTIVE",
    "OUTSIDE_EMPLOYMENT", "RECENT_TRANSITION", "SESSION_REQUIRES_REVIEW",
    "ALREADY_CHECKED_IN", "NO_OPEN_SESSION",
    "PREVIOUS_CHECKOUT_MISSING", "SHIFT_DIRECTION_UNCLEAR", "ATTENDANCE_PERIOD_LOCKED",
}


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    message: str
    sqlite_code: int | None = None


def classify_error(exc, *, phase):
    """Use exception type and SQLite numeric code, not arbitrary messages."""
    if isinstance(exc, SchemaVersionError):
        return ErrorInfo("SCHEMA_UNSUPPORTED", "DB 스키마 버전을 확인하세요.")
    if isinstance(exc, sqlite3.Error):
        code = getattr(exc, "sqlite_errorcode", None)
        primary = code & 255 if type(code) is int else None
        if primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return ErrorInfo("DB_BUSY", "DB 잠금 상태를 확인하세요.", code)
        if primary in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return ErrorInfo("DB_CORRUPT", "DB 무결성 및 백업을 확인하세요.", code)
        if primary in (sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN):
            return ErrorInfo("DB_STORAGE", "DB 권한, 경로 및 디스크 공간을 확인하세요.", code)
        if isinstance(exc, sqlite3.IntegrityError):
            return ErrorInfo("DB_CONSTRAINT", "DB 데이터 제약조건 위반을 확인하세요.", code)
        return ErrorInfo("DB_ERROR", "SQLite 오류를 확인하세요.", code)
    if phase == "INPUT":
        return ErrorInfo("INPUT_ERROR", "RFID 입력 장치 및 콘솔 상태를 확인하세요.")
    if phase == "OUTPUT":
        return ErrorInfo("OUTPUT_ERROR", "화면 출력 환경을 확인하세요.")
    if phase == "SOUND":
        return ErrorInfo("SOUND_ERROR", "비프음 재생 환경을 확인하세요.")
    if phase == "POST_COMMIT":
        return ErrorInfo("POST_COMMIT_STATE", "저장 후 내부 상태 갱신 오류입니다. 재시작하세요.")
    if isinstance(exc, FileNotFoundError) and phase == "CONNECT":
        return ErrorInfo("DB_NOT_FOUND", "DB 파일 경로를 확인하세요.")
    if isinstance(exc, ConfigurationError) or (phase == "STARTUP" and isinstance(exc, (ValueError, RuntimeError))):
        return ErrorInfo("CONFIG_ERROR", "지점, 단말기 및 프로그램 설정을 확인하세요.")
    if isinstance(exc, (OSError, PermissionError)):
        return ErrorInfo("OS_ERROR", "파일 권한 및 운영체제 상태를 확인하세요.")
    return ErrorInfo("UNEXPECTED_ERROR", "관리자가 시스템 로그를 확인하세요.")


def _event_id(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else "-"
    except (ValueError, AttributeError):
        return "-"


def _reason(value):
    if not value:
        return "-"
    if not isinstance(value, str):
        return "OTHER"
    parts = value.split(";")
    if len(parts) > 2:
        return "OTHER"
    return ";".join(p if p in REASONS else "OTHER" for p in parts)


def log_result(logger, result, scan_no):
    """Called only after the service confirms DB commit; never log UID/name/employee id."""
    outcome = result.outcome if result.outcome in OUTCOMES else "OTHER"
    quality = result.clock_quality if result.clock_quality in CLOCK_QUALITIES else "OTHER"
    level = logger.info if outcome in {"CHECK_IN", "CHECK_OUT", "DUPLICATE"} and quality != "SUSPECT" else logger.warning
    level("TAG_COMMITTED scan=%d event_id=%s outcome=%s clock=%s reason=%s",
          scan_no, _event_id(result.event_id), outcome, quality, _reason(result.reason))


def log_error(logger, exc, *, phase, scan_no=0, committed=None, event_id=None):
    info = classify_error(exc, phase=phase)
    # No traceback text, exception str/repr, query parameters, file paths, or locals.
    # Function names/line numbers locate the innermost frame without user data.
    tb = exc.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    location = f"{tb.tb_frame.f_code.co_name}:{tb.tb_lineno}" if tb else "-"
    logger.error("FAILURE code=%s phase=%s scan=%d commit=%s event_id=%s sqlite_code=%s at=%s exception=%s",
                 info.code, phase, scan_no, "YES" if committed is True else "UNKNOWN" if committed is None else "NO",
                 _event_id(event_id), info.sqlite_code if info.sqlite_code is not None else "-",
                 location, type(exc).__name__)
    return info
