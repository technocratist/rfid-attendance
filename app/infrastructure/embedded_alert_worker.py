"""One scanner per live employee session. No reader, Tk or shared SQLite objects."""
from threading import Thread


class EmbeddedAlertWorker:
    RETRY_SECONDS = 5

    def __init__(self):
        self.worker = self.thread = None

    def start(self, db, branch, source, version, clock_hold, logger):
        if source != "HID" or version not in (11, 12) or self.thread is not None:
            return
        if clock_hold:
            logger.warning("ALERT_WORKER_CLOCK_HOLD")
            return
        self.logger = logger
        try:
            from app.infrastructure.attendance_alert_worker import AttendanceAlertWorker
            self.worker = AttendanceAlertWorker(db, branch)
            self.worker.logger = logger
            thread = Thread(target=self._serve, name="attendance-alerts", daemon=True)
            thread.start()
            self.thread = thread
        except Exception as exc:
            logger.warning("ALERT_WORKER_START_FAILED exception=%s", type(exc).__name__)

    def _serve(self):
        from scripts.windows_autostart import AlreadyRunning
        waiting = False
        try:
            while not self.worker.stop_event.is_set():
                try:
                    self.worker.run()
                    return
                except AlreadyRunning:
                    if not waiting:
                        self.logger.info("ALERT_WORKER_STANDBY")
                        waiting = True
                    self.worker.stop_event.wait(self.RETRY_SECONDS)
                except Exception as exc:
                    self.logger.warning("ALERT_WORKER_FAILED exception=%s", type(exc).__name__)
                    return
        finally:
            self.logger.info("ALERT_WORKER_STOP")

    def stop(self):
        if self.worker is not None:
            self.worker.stop()

    def close(self):
        self.stop()
        if self.thread is not None:
            self.thread.join()
