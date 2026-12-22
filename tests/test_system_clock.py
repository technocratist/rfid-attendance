import unittest
from datetime import datetime, timezone
from dataclasses import replace
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from attendance_cli import run
from scripts import clock_status

from app.infrastructure.system_clock import ClockMonitor, local_datetime
from app.services.attendance_service import AttendanceService
from app.cli.output_handler import format_result
from scripts.release_clock_hold import release
import test_attendance_service as fixtures


class ClockTests(unittest.TestCase):
    def test_elapsed(self):
        self.assertEqual(ClockMonitor(1000,10).inspect(4600,3610).quality,'LOCAL')
    def test_boundary(self):
        self.assertEqual(ClockMonitor(1000,10).inspect(1065,70).quality,'LOCAL')
        self.assertEqual(ClockMonitor(1000,10).inspect(1066,70).reason,'CLOCK_DRIFT')
    def test_backward(self):
        self.assertEqual(ClockMonitor(1000,10).inspect(999,11).reason,'CLOCK_REVERSED')
    def test_mono_backward(self):
        self.assertEqual(ClockMonitor(1000,10).inspect(1001,9).reason,'MONOTONIC_REVERSED')
    def test_accumulated_drift(self):
        c=ClockMonitor(1000,10)
        self.assertEqual(c.inspect(1013,20).quality,'LOCAL')
        self.assertEqual(c.inspect(1026,30).reason,'CLOCK_DRIFT')
    def test_sticky(self):
        c=ClockMonitor(1000,10)
        c.inspect(2000,11)
        self.assertEqual(c.inspect(1002,12).quality,'SUSPECT')
    def test_kst_midnight(self):
        epoch=int(datetime(2026,12,19,15,tzinfo=timezone.utc).timestamp())
        self.assertEqual(local_datetime(epoch).isoformat(),'2026-12-20T00:00:00+09:00')


class ClockIntegrationTests(unittest.TestCase):
    setUp=fixtures.ServiceTests.setUp
    tearDown=fixtures.ServiceTests.tearDown
    tag=fixtures.ServiceTests.tag
    count=fixtures.ServiceTests.count

    def restart(self, offset):
        self.service=AttendanceService(self.db,'b','d',
             clock_monitor=ClockMonitor(self.scan.tagged_at+offset,1.0+offset))

    def test_clock_before_first_tag(self):
        result=self.tag(3600,received_monotonic=2)
        self.assertEqual((result.outcome,result.clock_quality),('REVIEW','SUSPECT'))
        self.assertEqual(self.count('attendance_records'),0)

    def test_forward_no_checkout(self):
        self.tag()
        result=self.tag(3600,received_monotonic=2)
        self.assertEqual((result.outcome,result.clock_quality),('REVIEW','SUSPECT'))
        self.assertEqual(self.db.execute('SELECT status FROM attendance_records').fetchone()[0],'OPEN')
        self.assertEqual(self.db.execute("SELECT count(*) FROM attendance_events WHERE clock_quality='SUSPECT'").fetchone()[0],1)
        self.assertIn('SUSPECT',format_result(result))

    def test_restart_keeps_hold(self):
        self.tag(3600,received_monotonic=2)
        self.restart(10)
        self.assertEqual(self.tag(10).clock_quality,'SUSPECT')
        self.assertEqual(self.count('attendance_records'),0)

    def test_restart_clock_behind_device_even_unknown_card(self):
        self.tag()
        self.restart(-10)
        result=self.tag(-10,normalized_uid='AAAA')
        self.assertEqual((result.outcome,result.reason),('REVIEW','CLOCK_REVERSED_DB'))

    def test_invalid_uid_stays_invalid(self):
        result=self.tag(3600,received_monotonic=2,normalized_uid=None,reason='INVALID_UID_FORMAT')
        self.assertEqual((result.outcome,result.clock_quality),('INVALID','SUSPECT'))

    def test_manual_never_creates_work(self):
        self.assertEqual(self.tag(input_source='MANUAL_TEST').clock_quality,'LOCAL')
        self.assertEqual(self.count('attendance_records'),0)

    def test_release_ignores_future_suspect(self):
        self.tag()
        self.tag(3600,received_monotonic=2)
        release(self.db,'b','d','Verified clock and reviewed events',now=self.scan.tagged_at+10)
        self.assertEqual(self.count('audit_logs'),1)
        self.restart(10)
        self.assertEqual(self.tag(10).outcome,'CHECK_OUT')
        self.assertEqual(self.count('attendance_events'),3)

    def test_release_refuses_behind(self):
        self.tag()
        self.tag(-1)
        with self.assertRaises(RuntimeError):
            release(self.db,'b','d','Attempted recovery',now=self.scan.tagged_at-1)
        self.assertIsNotNone(self.service.clock_state.get_hold())
        self.assertEqual(self.count('audit_logs'),0)

    def test_release_rollback(self):
        self.tag(3600,received_monotonic=2)
        self.db.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON audit_logs BEGIN SELECT RAISE(ABORT,'test'); END")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            release(self.db,'b','d','Test rollback',now=self.scan.tagged_at+10)
        self.assertIsNotNone(self.service.clock_state.get_hold())

    def test_hold_and_event_atomic(self):
        self.db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON attendance_events BEGIN SELECT RAISE(ABORT,'test'); END")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.tag(3600,received_monotonic=2)
        self.assertIsNone(self.service.clock_state.get_hold())
        self.assertEqual(self.count('attendance_events'),0)

    def test_cli_suspect_feedback_after_commit(self):
        scan=replace(self.scan,tagged_at=self.scan.tagged_at+3600,received_monotonic=2)
        lines=[]; outcomes=[]
        def player(outcome, **kw):
            self.assertFalse(self.db.in_transaction)
            outcomes.append(outcome)
            return True
        with patch('attendance_cli.iter_rfid_inputs', return_value=iter([scan])):
            code=run(self.db,'b','d',source='HID',emit=lines.append,player=player,
                clock_monitor=ClockMonitor(self.scan.tagged_at,1.0))
        self.assertEqual((code,outcomes),(0,['REVIEW']))
        self.assertTrue(any('SUSPECT' in line for line in lines))

class WindowsStatusTests(unittest.TestCase):
    def test_query_only(self):
        with patch.object(clock_status.sys,'platform','win32'), patch.object(
            clock_status.subprocess,'run',return_value=SimpleNamespace(
                stdout='Time source status',stderr='',returncode=0)) as runner, redirect_stdout(StringIO()):
            self.assertEqual(clock_status.main(),0)
        self.assertEqual(runner.call_args.args[0],['w32tm.exe','/query','/status'])
