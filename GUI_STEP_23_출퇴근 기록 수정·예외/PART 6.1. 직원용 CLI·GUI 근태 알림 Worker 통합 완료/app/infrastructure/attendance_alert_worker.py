"""Shared scanner, independent of both UI event loops and the RFID reader."""
from pathlib import Path
from threading import Event
import logging
import sqlite3
from app.infrastructure.system_clock import ClockMonitor,capture_clock
from app.services.attendance_alert import inspect_branch
from app.services.attendance_correction_service import CorrectionError
from app.models.calendar_query import CalendarQueryUnavailable
from scripts.windows_autostart import instance_lock


class AttendanceAlertWorker:
    def __init__(self,db,branch,*,clock=capture_clock):
        self.path=Path(db).expanduser().resolve()
        self.branch=branch
        self.logger=logging
        self.clock=clock
        self.monitor=ClockMonitor(*clock())
        self.stop_event=Event()
        self.lock=self.path.with_name(self.path.name+".alerts."+branch.encode().hex()+".lock")

    def stop(self,*_):
        self.stop_event.set()

    def tick(self):
        wall,mono=self.clock()
        if self.monitor.inspect(wall,mono).quality=="SUSPECT":
            raise RuntimeError("Clock anomaly: verify system time and restart the worker")
        return inspect_branch(self.path,self.branch,wall)

    def run(self,once=False):
        if not self.path.is_file():
            raise FileNotFoundError("Existing DB required")
        with instance_lock(self.lock):
            self.logger.info("ALERT_WORKER_ACTIVE")
            while not self.stop_event.is_set():
                try:
                    delay,events=self.tick()
                    if events or once:
                        self.logger.info("Attendance alert transitions: %d",len(events))
                except (OSError,sqlite3.Error,CorrectionError,CalendarQueryUnavailable) as err:
                    if once:
                        raise
                    self.logger.warning("Alert scan failed (%s), retry in 5s",type(err).__name__)
                    delay=5
                if once:
                    break
                self.stop_event.wait(delay)
