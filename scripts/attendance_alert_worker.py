"""Run from project root with python -m scripts.attendance_alert_worker."""
import argparse
import logging
import signal
from app.infrastructure.attendance_alert_worker import AttendanceAlertWorker
from scripts.windows_autostart import AlreadyRunning


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",required=True)
    p.add_argument("--branch-code",required=True)
    p.add_argument("--once",action="store_true",help="run one live scan and commit")
    args=p.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    worker=AttendanceAlertWorker(args.db,args.branch_code)
    signal.signal(signal.SIGINT,worker.stop)
    signal.signal(signal.SIGTERM,worker.stop)
    try:
        worker.run(args.once)
    except AlreadyRunning:
        logging.error("Worker already running or exclusive lock unavailable")
        return 2
    except Exception as err:
        logging.error("Worker stopped (%s). Check v11~v12 DB, branch, clock and file permissions.",type(err).__name__)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
