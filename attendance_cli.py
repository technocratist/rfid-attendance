"""STEP 16.1 CLI: presentation with unchanged attendance and commit boundaries."""
import argparse
from contextlib import closing
import sys

from app.database.connection import get_connection
from app.database.schema_versions import supports_attendance_schema, schema_version
from app.cli.input_handler import iter_rfid_inputs
from app.cli.output_handler import format_result, show_banner
from app.cli.rich_output import create_presentation
from app.cli.error_handler import log_result, log_error
from app.infrastructure.logging_config import DEFAULT_LOG_DIR, configure_logging, close_logging, get_logger
from app.infrastructure.sound_player import play_sound
from app.infrastructure.backup_worker import BackupWorker
from app.infrastructure.embedded_alert_worker import EmbeddedAlertWorker
from app.services.backup_service import DEFAULT_INTERVAL_MINUTES, DEFAULT_KEEP
from app.models.exceptions import ConfigurationError, SchemaVersionError, PostCommitStateError
from app.repositories.settings_repository import SettingsRepository
from app.services.attendance_service import AttendanceService


def _safe_notice(emit, message):
    try:
        emit(message)
    except Exception:
        try:
            print(message, file=sys.stderr)
        except Exception:
            pass


def run(conn, branch_code, device_code, *, source='MANUAL_TEST', sound=True,
        reader=input, emit=print, player=play_sound, clock_monitor=None, logger=None,
        backup_worker=None, presentation=None, lifecycle=None, alerts=None):
    logger = logger if logger is not None else get_logger()
    if not supports_attendance_schema(conn):
        raise SchemaVersionError('지원하지 않는 DB 스키마 버전')
    device = conn.execute('''SELECT b.branch_id,b.branch_code,b.timezone,d.device_id,d.device_code,d.is_active
        FROM branches b JOIN devices d ON d.branch_id=b.branch_id
        WHERE b.branch_code=? AND d.device_code=?''', (branch_code,device_code)).fetchone()
    if device is None or not device['is_active'] or device['timezone'] != 'Asia/Seoul':
        raise ConfigurationError('지점/단말기 설정 오류 또는 비활성 단말기')
    if source not in ('HID','MANUAL_TEST'):
        raise ConfigurationError('잘못된 입력 모드')
    settings = SettingsRepository(conn)
    for key in ('duplicate_window_seconds','review_session_max_seconds'):
        try:
            settings.positive_int(key)
        except (ValueError, RuntimeError) as exc:
            raise ConfigurationError('잘못된 출퇴근 설정') from exc
    service = AttendanceService(conn,device['branch_id'],device['device_id'],clock_monitor=clock_monitor)
    logger.info("DB_READY schema=%s mode=%s sound=%s", schema_version(conn), source, "ON" if sound else "OFF")
    clock_hold = bool(service.clock_state.get_hold())
    if clock_hold:
        logger.warning("CLOCK_HOLD_ACTIVE")
    if alerts is not None:
        alerts.start(conn.execute("PRAGMA database_list").fetchone()[2], branch_code,
                     source, schema_version(conn), clock_hold, logger)
    backup_state = "OFF"
    if backup_worker is not None:
        try:
            backup_worker.start()
            backup_state = "STARTED"
        except Exception as exc:
            backup_state = "FAILED"
            logger.error("BACKUP_START_FAILED exception=%s", type(exc).__name__)
    if presentation is None:
        show_banner(device, source, emit, sound=sound, clock_hold=clock_hold,
                    backup_state=backup_state)
    else:
        presentation.show_banner(device, source, sound=sound, clock_hold=clock_hold,
                                 backup_state=backup_state, schema_version=schema_version(conn))

    def notice(message, *, level="info"):
        if presentation is None:
            emit(message)
        else:
            presentation.show_notice(message, level=level)

    def safe_notice(message, *, level="error"):
        _safe_notice(lambda msg: notice(msg, level=level), message)

    warned = False

    def notify(outcome, scan_no, *, committed, event_id=None):
        nonlocal warned
        if not sound:
            return
        try:
            ok = player(outcome,enabled=True)
        except Exception as exc:
            if not warned:
                log_error(logger, exc, phase="SOUND", scan_no=scan_no,
                          committed=committed, event_id=event_id)
            ok = False
        if not ok and not warned:
            logger.warning("SOUND_UNAVAILABLE scan=%d", scan_no)
            safe_notice('경고: 비프음 재생 불가. 화면을 확인하세요.', level='warning')
            warned = True

    scan_no = 0
    scans = iter_rfid_inputs(input_source=source,reader=reader)
    while True:
        if lifecycle is not None:
            lifecycle("IDLE")
        try:
            scan = next(scans)
        except StopIteration:
            logger.info("INPUT_END received=%d", scan_no)
            notice('프로그램 종료')
            return 0
        except Exception as exc:
            info = log_error(logger, exc, phase="INPUT", scan_no=scan_no+1, committed=False)
            safe_notice(f'입력 오류 [{info.code}]: {info.message}')
            notify("ERROR", scan_no+1, committed=False)
            return 1
        scan_no += 1
        if lifecycle is not None:
            lifecycle("IN_FLIGHT")
        try:
            result = service.process(scan)
        except PostCommitStateError as exc:
            # The event was committed even though memory-state update failed.
            log_result(logger, exc.result, scan_no)
            info = log_error(logger, exc, phase="POST_COMMIT", scan_no=scan_no,
                             committed=True, event_id=exc.result.event_id)
            safe_notice(f'저장 완료 후 내부 오류 [{info.code}]: 자동 재태그 금지. 관리자 확인 후 재시작하세요.')
            notify("ERROR", scan_no, committed=True, event_id=exc.result.event_id)
            return 1
        except Exception as exc:
            info = log_error(logger, exc, phase="PROCESS", scan_no=scan_no, committed=None)
            safe_notice(f'처리 오류 [{info.code}]: 저장 성공을 확인할 수 없습니다. {info.message} 관리자 확인 후 재시작하세요.')
            notify("ERROR", scan_no, committed=None)
            return 1

        # DB commit confirmed: output or sound cannot undo it.
        if alerts is not None and getattr(result, "clock_quality", None) == "SUSPECT":
            alerts.stop()
        log_result(logger, result, scan_no)
        try:
            if presentation is None:
                emit(format_result(result))
            else:
                presentation.show_result(result)
        except Exception as exc:
            info = log_error(logger, exc, phase="OUTPUT", scan_no=scan_no,
                             committed=True, event_id=result.event_id)
            safe_notice(f'저장 완료 후 화면 오류 [{info.code}]: 자동 재태그 금지. DB 확인 후 재시작하세요.')
            notify("ERROR", scan_no, committed=True, event_id=result.event_id)
            return 1
        notify(result.outcome, scan_no, committed=True, event_id=result.event_id)


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description='RFID attendance CLI')
    parser.add_argument('--db',required=True)
    parser.add_argument('--branch-code',required=True)
    parser.add_argument('--device-code',required=True)
    parser.add_argument('--hid',action='store_true',help='실제 출퇴근 기록 허용')
    parser.add_argument('--no-sound',action='store_true')
    parser.add_argument('--plain',action='store_true',help='Rich 스타일 없이 일반 텍스트 출력')
    parser.add_argument('--log-dir',default=str(DEFAULT_LOG_DIR),help='운영 로그 디렉터리')
    parser.add_argument("--backup-dir", help="백업 저장 상위 폴더 (기본: DB 폴더/backups)")
    parser.add_argument("--backup-interval-minutes", type=int, default=DEFAULT_INTERVAL_MINUTES)
    parser.add_argument("--backup-keep", type=int, default=DEFAULT_KEEP)
    parser.add_argument("--no-auto-backup", action="store_true", help="자동 백업 비활성화 (수동 백업은 가능)")
    args = parser.parse_args(argv)
    if not 1 <= args.backup_interval_minutes <= 10080 or not 1 <= args.backup_keep <= 10000:
        parser.error("backup interval: 1~10080 minutes; keep: 1~10000")
    return args


def main(argv=None, *, lifecycle=None):
    return _run_args(_parse_args(argv), lifecycle=lifecycle)


def _run_args(args, *, lifecycle=None):
    try:
        logger = configure_logging(args.log_dir)
    except (OSError, ValueError):
        _safe_notice(lambda s: print(s,file=sys.stderr),
                     '실행 오류 [LOG_INIT_ERROR]: 로그 파일 생성 불가. 권한과 디스크 공간을 확인하세요.')
        return 1

    code = 1
    phase = "CONNECT"
    backup_worker = None
    try:
        logger.info("APP_START step=16.2")
        try:
            presentation = create_presentation(plain=args.plain)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            presentation = None
            logger.warning("CLI_RICH_UNAVAILABLE exception=%s", type(exc).__name__)
            _safe_notice(lambda msg: print(msg, file=sys.stderr),
                         "Rich 화면 사용 불가: 일반 텍스트 모드로 실행합니다.")
        with closing(get_connection(args.db)) as conn, closing(EmbeddedAlertWorker()) as alerts:
            phase = "STARTUP"
            if not args.no_auto_backup:
                backup_worker = BackupWorker(args.db, args.backup_dir,
                                             args.backup_interval_minutes, args.backup_keep, logger)
            else:
                logger.warning("BACKUP_DISABLED")
            code = run(conn,args.branch_code,args.device_code,
                       source='HID' if args.hid else 'MANUAL_TEST',
                       sound=not args.no_sound, logger=logger, backup_worker=backup_worker,
                       reader=input if presentation is None else presentation.read,
                       presentation=presentation, lifecycle=lifecycle, alerts=alerts)
            phase = "CLEANUP"
        return code
    except KeyboardInterrupt:
        code = 130
        logger.warning("APP_INTERRUPTED phase=%s commit=UNKNOWN",phase)
        _safe_notice(print,'\n프로그램 종료. 마지막 처리 결과는 DB에서 확인하세요.')
        return code
    except Exception as exc:
        code = 1
        info = log_error(logger, exc, phase=phase, committed=False if phase=="CONNECT" else None)
        _safe_notice(lambda s: print(s,file=sys.stderr),f'실행 오류 [{info.code}]: {info.message}')
        return code
    finally:
        if backup_worker is not None:
            backup_worker.close()
        logger.info("APP_STOP exit_code=%d", code)
        close_logging(logger)


def run_direct(argv=None):
    """Public script entry, with the same guard as packaged CLI/GUI."""
    import sqlite3
    from pathlib import Path
    from scripts.windows_autostart import ROOT, instance_lock, check_config, AlreadyRunning
    from app.infrastructure.attendance_recovery import run_locked_cli, RecoveryRequired
    args = _parse_args(argv)
    try:
        db = Path(args.db).expanduser().resolve()
        with instance_lock(ROOT / ".runtime" / "attendance.lock"), \
                instance_lock(db.with_name(db.name + ".rfid-launcher.lock")):
            check_config(db, args.branch_code, args.device_code)
            args.db = str(db)
            return run_locked_cli(db, args.branch_code, args.device_code,
                                  lambda lifecycle: _run_args(args, lifecycle=lifecycle))
    except AlreadyRunning:
        print("STARTUP_ALREADY_RUNNING: CLI 또는 직원용 GUI가 실행 중입니다.", file=sys.stderr)
        return 4
    except RecoveryRequired:
        print("RECOVERY_REQUIRED: DB/로그 확인 후 관리자 복구 확인이 필요합니다.", file=sys.stderr)
        return 20
    except KeyboardInterrupt:
        return 130
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        print("STARTUP_ERROR: DB, 설정 및 복구 저널을 확인하세요.", file=sys.stderr)
        return 11


if __name__ == '__main__':
    raise SystemExit(run_direct())
