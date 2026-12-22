"""STEP 11 entry point. Explicit DB and device selection prevents accidental writes."""
import argparse
from contextlib import closing
import sqlite3
import sys
from app.database.connection import get_connection
from app.cli.input_handler import iter_rfid_inputs
from app.cli.output_handler import format_result, show_banner
from app.infrastructure.sound_player import play_sound
from app.repositories.settings_repository import SettingsRepository
from app.services.attendance_service import AttendanceService


def run(conn, branch_code, device_code, *, source='MANUAL_TEST', sound=True,
        reader=input, emit=print, player=play_sound, clock_monitor=None):
    if conn.execute('PRAGMA user_version').fetchone()[0] != 1:
        raise RuntimeError('지원하지 않는 DB 스키마 버전')
    device = conn.execute('''SELECT b.branch_id,b.branch_code,b.timezone,d.device_id,d.device_code,d.is_active
        FROM branches b JOIN devices d ON d.branch_id=b.branch_id
        WHERE b.branch_code=? AND d.device_code=?''', (branch_code,device_code)).fetchone()
    if device is None or not device['is_active'] or device['timezone'] != 'Asia/Seoul':
        raise ValueError('지점/단말기 설정 오류 또는 비활성 단말기')
    settings = SettingsRepository(conn)
    for key in ('duplicate_window_seconds','review_session_max_seconds'):
        settings.positive_int(key)
    service = AttendanceService(conn,device['branch_id'],device['device_id'],clock_monitor=clock_monitor)
    show_banner(device,source,emit)
    if service.clock_state.get_hold():
        emit("경고: 단말기 시간 차단 상태입니다. 태그는 검토용으로만 저장됩니다.")
    else:
        emit("Clock: LOCAL | 시간 검증: 로컬 편차 감시 (외부 동기화 검증 아님)")
    warned = False
    def notify(outcome):
        nonlocal warned
        if not player(outcome,enabled=sound) and not warned:
            emit('경고: 비프음 재생 불가. 화면을 확인하세요.')
            warned = True
    for scan in iter_rfid_inputs(input_source=source,reader=reader):
        try:
            result = service.process(scan)
        except (sqlite3.Error, RuntimeError, ValueError, OverflowError):
            emit('처리 오류: 저장 성공을 확인할 수 없습니다. 관리자 확인 후 재시작하세요.')
            notify('ERROR')
            return 1
        emit(format_result(result))
        notify(result.outcome)
    emit('프로그램 종료')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='RFID attendance CLI')
    parser.add_argument('--db',required=True)
    parser.add_argument('--branch-code',required=True)
    parser.add_argument('--device-code',required=True)
    parser.add_argument('--hid',action='store_true',help='실제 출퇴근 기록 허용')
    parser.add_argument('--no-sound',action='store_true')
    args = parser.parse_args(argv)
    try:
        with closing(get_connection(args.db)) as conn:
            return run(conn,args.branch_code,args.device_code,source='HID' if args.hid else 'MANUAL_TEST',sound=not args.no_sound)
    except KeyboardInterrupt:
        print('\n프로그램 종료. 마지막 처리 결과는 DB에서 확인하세요.')
        return 130
    except (OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print(f'실행 오류: {exc}',file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
