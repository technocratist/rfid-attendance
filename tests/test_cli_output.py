import unittest
from unittest.mock import patch
from app.cli.output_handler import format_result
from app.infrastructure.sound_player import play_sound
from app.models.attendance_result import AttendanceResult
from attendance_cli import run
from app.infrastructure.system_clock import ClockMonitor
import test_attendance_service

class OutputTests(unittest.TestCase):
    def test_format(self):
        self.assertIn('출근 완료 | 김민수',format_result(AttendanceResult('e','CHECK_IN',0,employee_name='김민수')))
    def test_sound(self):
        calls=[]
        self.assertTrue(play_sound('CHECK_OUT',beep=lambda *a:calls.append(a),sleep=lambda _:None))
        self.assertEqual(calls,[(800,120),(800,120)])
    def test_disabled(self):
        self.assertTrue(play_sound('CHECK_IN',enabled=False,beep=lambda *a:self.fail()))
    def test_failure(self):
        def fail(*a): raise RuntimeError('audio')
        self.assertFalse(play_sound('CHECK_IN',beep=fail))

class CLITests(unittest.TestCase):
    def setUp(self):
        self.fixture=test_attendance_service.ServiceTests(); self.fixture.setUp(); self.addCleanup(self.fixture.tearDown)
        self.db=self.fixture.db
    def execute(self,source='MANUAL_TEST'):
        lines=[]; sounds=[]
        def player(outcome,**kw):
            self.assertFalse(self.db.in_transaction)
            sounds.append(outcome); return True
        with patch('attendance_cli.iter_rfid_inputs',return_value=iter([self.fixture.scan if source=='HID' else __import__('dataclasses').replace(self.fixture.scan,input_source=source)])):
            code=run(self.db,'b','d',source=source,emit=lines.append,player=player,clock_monitor=ClockMonitor(self.fixture.scan.tagged_at,self.fixture.scan.received_monotonic))
        return code,lines,sounds
    def test_manual(self):
        code,lines,sounds=self.execute(); self.assertEqual((code,sounds),(0,['REVIEW'])); self.assertEqual(self.fixture.count('attendance_records'),0)
    def test_hid(self):
        code,lines,sounds=self.execute('HID'); self.assertEqual((code,sounds),(0,['CHECK_IN'])); self.assertEqual(self.fixture.count('attendance_records'),1)
    def test_rollback(self):
        self.db.execute("CREATE TRIGGER fail_cli BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'test'); END")
        code,lines,sounds=self.execute('HID'); self.assertEqual((code,sounds),(1,['ERROR'])); self.assertEqual(self.fixture.count('attendance_events'),0)
    def test_bad_device(self):
        with self.assertRaises(ValueError): run(self.db,'b','missing',emit=lambda _:None)
