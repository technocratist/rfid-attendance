"""CLI presentation only; never changes attendance data."""
from app.infrastructure.system_clock import local_datetime
import unicodedata

LABELS = {'CHECK_IN':'출근 완료','CHECK_OUT':'퇴근 완료','DUPLICATE':'중복 태그',
          'UNREGISTERED':'미등록 카드','INACTIVE':'사용 불가','REVIEW':'관리자 검토 필요','INVALID':'잘못된 입력'}

SHIFT_MESSAGES = {
    "PREVIOUS_CHECKOUT_MISSING": "이전 근무일 퇴근 누락 · 관리자에게 확인을 요청해주세요.",
    "SHIFT_DIRECTION_UNCLEAR": "출퇴근 구분이 어려워 처리하지 않았습니다. 관리자에게 확인해주세요.",
    "ATTENDANCE_PERIOD_LOCKED": "확정된 근태·급여 기간입니다. 관리자에게 확인해주세요.",
}


def reason_text(code):
    return SHIFT_MESSAGES.get(code,code)


def safe_text(value):
    return ''.join(c if not unicodedata.category(c).startswith('C') else '?' for c in str(value))

def format_result(result):
    stamp = local_datetime(result.tagged_at).strftime('%Y-%m-%d %H:%M:%S')
    parts = [f'[{stamp}] {LABELS.get(result.outcome, "알 수 없는 결과")}']
    if result.employee_name:
        parts.append(safe_text(result.employee_name))
    if result.reason:
        parts.append(safe_text(reason_text(result.reason)))
    if result.clock_quality == "SUSPECT":
        parts.append("시간 이상: SUSPECT")
    return ' | '.join(parts)

def show_banner(device, source, emit=print, *, sound=True, clock_hold=False, backup_state="OFF"):
    emit('========================================')
    emit('RFID 출퇴근 관리 시스템 | STEP 16.1')
    emit(f'지점: {safe_text(device["branch_code"])} / 단말기: {safe_text(device["device_code"])}')
    emit(f'DB: CONNECTED | 입력 모드: {source}')
    if source == 'MANUAL_TEST':
        emit('테스트 모드: 근무 기록은 변경하지 않으며 검토 이벤트는 저장합니다.')
    emit('단말 상태: 활성')
    emit(f"비프음 설정: {'ON (재생 시 장치 상태 확인)' if sound else 'OFF'}")
    emit("자동 백업: " + {"OFF": "OFF", "STARTED": "ON (백업 성공 여부는 로그 확인)", "FAILED": "시작 실패"}[backup_state])
    if clock_hold:
        emit("경고: 단말기 시간 차단 상태입니다. 태그는 검토용으로만 저장됩니다.")
    else:
        emit("Clock: LOCAL | 시간 검증: 로컬 편차 감시 (외부 동기화 검증 아님)")
    emit('Ctrl+C 또는 EOF로 종료 | 콘솔 포커스 유지')
    emit('========================================')
