import sqlite3
import unittest
from pathlib import Path
from dataclasses import replace
from app.models.rfid_input import RFIDInput
from app.services.attendance_service import AttendanceService
from app.infrastructure.system_clock import ClockMonitor

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.executescript((Path(__file__).resolve().parents[1]/'app/database/schema_v1.sql').read_text(encoding='utf-8'))
        self.db.executescript("""INSERT INTO branches(branch_id,branch_code,name) VALUES ('b','b','Test');
        INSERT INTO devices(device_id,branch_id,device_code,name) VALUES ('d','b','d','Test');
        INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES ('a','a','test','Test');
        INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES ('e','b','e','Test','2026-01-01');
        INSERT INTO rfid_cards(card_id,branch_id,uid,card_number) VALUES ('c','b','0001234567','001');
        INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES ('as','b','c','e',100,'a');""")
        self.scan=RFIDInput('0001234567','0001234567',1797520000,1.0,'HID')
        self.service=AttendanceService(self.db,'b','d',clock_monitor=ClockMonitor(self.scan.tagged_at,self.scan.received_monotonic))
    def tearDown(self): self.db.close()
    def tag(self,offset=0,**kw): return self.service.process(replace(self.scan,tagged_at=self.scan.tagged_at+offset,received_monotonic=kw.pop("received_monotonic",1.0+offset),**kw))
    def count(self,table): return self.db.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def test_cycle(self):
        a=self.tag(); b=self.tag(3600); c=self.tag(7200)
        self.assertEqual((a.outcome,b.outcome,c.outcome),('CHECK_IN','CHECK_OUT','CHECK_IN'))
        self.assertEqual(a.record_id,b.record_id); self.assertEqual(self.count('attendance_records'),2)
    def test_duplicate(self):
        self.tag(); self.assertEqual(self.tag(2).outcome,'DUPLICATE'); self.assertEqual(self.tag(5).outcome,'CHECK_OUT')
    def test_manual(self):
        self.assertEqual(self.tag(input_source='MANUAL_TEST').outcome,'REVIEW'); self.assertEqual(self.count('attendance_records'),0)
    def test_invalid(self): self.assertEqual(self.tag(normalized_uid=None,reason='INVALID_UID_FORMAT').outcome,'INVALID')
    def test_unknown(self): self.assertEqual(self.tag(normalized_uid='999').outcome,'UNREGISTERED')
    def test_inactive(self):
        self.db.execute("UPDATE card_assignments SET returned_at=200, returned_by='a', return_reason='lost'"); self.db.execute("UPDATE rfid_cards SET status='LOST'"); self.assertEqual(self.tag().outcome,'INACTIVE')
    def test_overnight(self):
        a=self.tag(); b=self.tag(12*3600); self.assertEqual(b.outcome,'CHECK_OUT'); self.assertEqual(a.record_id,b.record_id)
    def test_long(self):
        self.tag(); self.assertEqual(self.tag(57601).outcome,'REVIEW'); self.assertIsNone(self.db.execute('SELECT check_out_at FROM attendance_records').fetchone()[0])
    def test_clock(self):
        self.tag(); self.assertEqual(self.tag(-1).outcome,'REVIEW')
    def test_rollback(self):
        self.db.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.tag()
        self.assertEqual(self.count('attendance_events'),0); self.assertFalse(self.db.in_transaction)
