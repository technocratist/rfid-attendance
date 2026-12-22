import io
import logging
from contextlib import redirect_stderr
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.cli.error_handler import classify_error, log_error, log_result
from app.infrastructure.logging_config import configure_logging, close_logging, SafeRotatingFileHandler
from app.infrastructure.system_clock import ClockMonitor
from app.models.attendance_result import AttendanceResult
from app.models.exceptions import ConfigurationError, SchemaVersionError
from attendance_cli import main, run
import test_attendance_service as fixtures


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.logger = configure_logging(self.path)
        self.addCleanup(close_logging, self.logger)

    def read(self, name):
        return (self.path / name).read_text(encoding="utf-8")

    def test_level_and_timezone(self):
        self.logger.info("START")
        self.logger.warning("WARN")
        self.logger.error("ERR")
        attendance = self.read("attendance.log")
        errors = self.read("error.log")
        self.assertIn("+09:00", attendance)
        self.assertIn("START", attendance)
        self.assertIn("WARN", attendance)
        self.assertIn("ERR", attendance)
        self.assertNotIn("START", errors)
        self.assertNotIn("WARN", errors)
        self.assertIn("ERR", errors)

    def test_rotation(self):
        configure_logging(self.path, max_bytes=160, backup_count=2)
        for i in range(30):
            self.logger.error("TEST_ROTATE number=%d",i)
        close_logging(self.logger)
        for name in ("attendance.log","error.log"):
            self.assertTrue((self.path/(name+".1")).is_file())
            self.assertLessEqual(len(list(self.path.glob(name+"*"))),3)
            self.assertIn("number=29",self.read(name))

    def test_reconfigure_no_duplicates(self):
        configure_logging(self.path)
        self.logger.info("SINGLE_MESSAGE")
        self.assertEqual(self.read("attendance.log").count("SINGLE_MESSAGE"),1)

    def test_startup_dir_conflict(self):
        existing = self.path/"file"
        existing.touch()
        with self.assertRaises(OSError):
            configure_logging(existing)

    def test_runtime_failure_warning_is_nonfatal_and_once(self):
        stream = io.StringIO()
        handler = next(h for h in self.logger.handlers if isinstance(h,SafeRotatingFileHandler))
        with redirect_stderr(stream), patch.object(handler,'shouldRollover',side_effect=OSError("private")):
            self.logger.info("FIRST")
            self.logger.info("SECOND")
        self.assertEqual(stream.getvalue().count("시스템 로그 기록 실패"),1)
        self.assertNotIn("private",stream.getvalue())
        self.assertTrue(handler.write_failed)

    def test_result_privacy(self):
        eid = str(uuid4())
        result = AttendanceResult(eid,"REVIEW",0,"PRIVATE_000123\nINJECT",
                                  "EMP-SECRET","김민수","REC-SECRET","LOCAL")
        log_result(self.logger,result,1)
        log = self.read("attendance.log")
        self.assertIn(eid,log)
        self.assertIn("reason=OTHER",log)
        for private in ("PRIVATE_000123","INJECT","EMP-SECRET","김민수","REC-SECRET"):
            self.assertNotIn(private,log)

    def test_exception_privacy(self):
        try:
            raise ValueError("secret/path and UID 0001234567")
        except ValueError as exc:
            log_error(self.logger,exc,phase="PROCESS")
        log = self.read("error.log")
        self.assertIn("exception=ValueError",log)
        self.assertNotIn("secret/path",log)
        self.assertNotIn("0001234567",log)
        self.assertIn("at=test_exception_privacy:",log)

    def test_classification(self):
        self.assertEqual(classify_error(ConfigurationError(),phase="STARTUP").code,"CONFIG_ERROR")
        self.assertEqual(classify_error(SchemaVersionError(),phase="STARTUP").code,"SCHEMA_UNSUPPORTED")
        self.assertEqual(classify_error(FileNotFoundError(),phase="CONNECT").code,"DB_NOT_FOUND")
        self.assertEqual(classify_error(sqlite3.IntegrityError(),phase="PROCESS").code,"DB_CONSTRAINT")
        busy=sqlite3.OperationalError("private")
        busy.sqlite_errorcode=sqlite3.SQLITE_BUSY
        self.assertEqual(classify_error(busy,phase="PROCESS").code,"DB_BUSY")
        storage=sqlite3.OperationalError("private")
        storage.sqlite_errorcode=sqlite3.SQLITE_FULL
        self.assertEqual(classify_error(storage,phase="PROCESS").code,"DB_STORAGE")

    def test_main_missing_db(self):
        missing=self.path/"private-db-name.db"
        err=io.StringIO()
        with redirect_stderr(err):
            code=main(["--db",str(missing),"--branch-code","b","--device-code","d","--log-dir",str(self.path)])
        self.assertEqual(code,1)
        self.assertIn("DB_NOT_FOUND",err.getvalue())
        self.assertIn("APP_STOP exit_code=1",self.read("attendance.log"))
        self.assertNotIn("private-db-name",self.read("error.log"))
        self.assertFalse(missing.exists())

    def test_main_log_init_failure_prevents_db(self):
        path=self.path/"not-directory"
        path.touch()
        with redirect_stderr(io.StringIO()), patch("attendance_cli.get_connection") as connect:
            code=main(["--db","dummy","--branch-code","b","--device-code","d","--log-dir",str(path)])
        self.assertEqual(code,1)
        connect.assert_not_called()


class LoggingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.ServiceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.db=self.fixture.db
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.logger=configure_logging(self.path)
        self.addCleanup(close_logging,self.logger)
        self.lines=[]
        self.sounds=[]

    def logs(self,name="attendance.log"):
        return (self.path/name).read_text(encoding="utf-8")

    def execute(self,scans=None,**kwargs):
        scan=self.fixture.scan
        def player(outcome, **kw):
            self.assertFalse(self.db.in_transaction)
            self.sounds.append(outcome)
            return True
        opts=dict(source="HID",emit=self.lines.append,player=player,logger=self.logger,
                  clock_monitor=ClockMonitor(scan.tagged_at,scan.received_monotonic))
        opts.update(kwargs)
        with patch("attendance_cli.iter_rfid_inputs",return_value=iter([scan] if scans is None else scans)):
            return run(self.db,"b","d",**opts)

    def test_confirmed_commit_log(self):
        self.assertEqual(self.execute(),0)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("TAG_COMMITTED scan=1",self.logs())
        self.assertIn("outcome=CHECK_IN",self.logs())
        self.assertNotIn(self.fixture.scan.raw_uid,self.logs())
        self.assertEqual(self.sounds,["CHECK_IN"])
        self.assertEqual(self.logs("error.log"),"")

    def test_rollback_no_commit_log(self):
        self.db.execute("CREATE TRIGGER fail_log BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'private UID 0001234567'); END")
        self.assertEqual(self.execute(),1)
        self.assertEqual(self.fixture.count("attendance_events"),0)
        self.assertNotIn("TAG_COMMITTED",self.logs())
        self.assertIn("code=DB_CONSTRAINT phase=PROCESS",self.logs("error.log"))
        self.assertIn("commit=UNKNOWN",self.logs("error.log"))
        self.assertNotIn("0001234567",self.logs("error.log"))
        self.assertEqual(self.sounds,["ERROR"])

    def test_clock_review_warning(self):
        scan=replace(self.fixture.scan,tagged_at=self.fixture.scan.tagged_at+3600,
                     received_monotonic=self.fixture.scan.received_monotonic+1)
        self.assertEqual(self.execute([scan]),0)
        self.assertEqual(self.fixture.count("attendance_records"),0)
        self.assertIn("WARNING",self.logs())
        self.assertIn("outcome=REVIEW clock=SUSPECT reason=CLOCK_DRIFT",self.logs())
        self.assertEqual(self.logs("error.log"),"")

    def test_postcommit_guard_failure(self):
        with patch("app.infrastructure.duplicate_guard.DuplicateGuard.remember",side_effect=RuntimeError("private")):
            code=self.execute()
        self.assertEqual(code,1)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("TAG_COMMITTED",self.logs())
        self.assertIn("phase=POST_COMMIT scan=1 commit=YES",self.logs("error.log"))
        self.assertEqual(self.sounds,["ERROR"])

    def test_output_failure_preserves_record(self):
        with patch("attendance_cli.format_result",side_effect=RuntimeError("private")):
            code=self.execute()
        self.assertEqual(code,1)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("TAG_COMMITTED",self.logs())
        self.assertIn("phase=OUTPUT scan=1 commit=YES",self.logs("error.log"))
        self.assertEqual(self.sounds,["ERROR"])
        self.assertTrue(any("저장 완료 후" in line for line in self.lines))

    def test_expected_sound_failure_continues(self):
        self.assertEqual(self.execute(player=lambda *a,**k:False),0)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("SOUND_UNAVAILABLE",self.logs())
        self.assertEqual(self.logs("error.log"),"")

    def test_unexpected_sound_failure_continues(self):
        def player(*a,**kw):
            raise RuntimeError("secret")
        self.assertEqual(self.execute(player=player),0)
        self.assertEqual(self.fixture.count("attendance_records"),1)
        self.assertIn("phase=SOUND scan=1 commit=YES",self.logs("error.log"))
        self.assertNotIn("secret",self.logs("error.log"))

    def test_input_error_before_save(self):
        def reader(prompt):
            raise OSError("private UID")
        code=run(self.db,"b","d",source="HID",reader=reader,emit=self.lines.append,
                 sound=False,logger=self.logger)
        self.assertEqual(code,1)
        self.assertEqual(self.fixture.count("attendance_events"),0)
        self.assertIn("code=INPUT_ERROR phase=INPUT scan=1 commit=NO", self.logs("error.log"))
        self.assertNotIn("private UID",self.logs("error.log"))

    def test_disabled_sound_does_not_call_player(self):
        self.assertEqual(self.execute(sound=False,player=lambda *a,**k:self.fail("sound called")),0)
        self.assertEqual(self.fixture.count("attendance_records"),1)

if __name__=="__main__":
    unittest.main()
