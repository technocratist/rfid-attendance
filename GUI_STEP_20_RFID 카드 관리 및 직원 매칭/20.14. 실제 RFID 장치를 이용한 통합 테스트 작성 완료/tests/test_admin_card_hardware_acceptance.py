"""STEP 20.14: v8 SQLite + actual services; keyboard events are simulated."""
from contextlib import closing
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import time

from app.database.connection import get_connection
from app.gui.card_registration import RegistrationCapture, RegistrationLock
from app.infrastructure.system_clock import ClockMonitor
from app.models.auth import AdminPermissionDenied
from app.models.rfid_card import RfidCardInput, DuplicateCardUID, CardAssignmentError, RfidCardValidationError
from app.models.rfid_input import RFIDInput
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.admin_session_access import AdminSessionAccess
from app.services.attendance_service import AttendanceService
from app.services.auth_service import AuthService
from app.services.rfid_card_service import RfidCardService
from scripts.card_hardware_integration_test import (
    AcceptanceError, DB_NAME, CONFIG_NAME, MANIFEST, RECEIPT, collect, config_for,
    expected, open_fixture, prepare, rollback_probe, verify,
)
from scripts.windows_autostart import instance_lock, AlreadyRunning

UIDS = dict(A="0001234567", B="0007654321", C="0001111111", D="0002222222")
# Test-only credentials, never used for the actual hardware fixture.
PW = "test-only-Rfid20!password"


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rfid20-fixture-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.run = prepare(UIDS, base=self.base)
        self.db = self.run / DB_NAME

    def auth(self):
        auth = AuthService(self.db, config_for(self.run.name)["branch_code"], require_role_schema=True)
        auth.register_first_admin("test-owner","Test Owner",PW,PW)
        self.access = AdminSessionAccess(auth,auth.login("test-owner",PW))
        self.addCleanup(auth.logout)
        self.cards = RfidCardService(self.access)
        self.at = int(time.time())
        self.clock = patch("app.services.rfid_card_service.capture_clock", side_effect=lambda:(self.at,float(self.at)))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        return auth

    def scan_registration(self, key):
        result = []
        capture = RegistrationCapture(windowing_system="win32", on_uid=result.append,
                                      on_status=lambda *_:None)
        for char in UIDS[key]:
            self.assertEqual(capture.key(SimpleNamespace(keysym=char,char=char,state=8)), "break")
        self.assertEqual(capture.key(SimpleNamespace(keysym="Return",char="\r",state=8)), "break")
        self.assertEqual(result[-1],UIDS[key])
        capture.close()
        return result[-1]

    def card(self, key):
        return self.cards.register(RfidCardInput(self.scan_registration(key),"HW-"+key))

    def tick(self):
        self.at += 10

    def tag(self, key, action, outcome, reason=None, employee=None):
        self.tick()
        uid = UIDS[key]
        with closing(get_connection(self.db)) as conn:
            service = AttendanceService(conn,self.run.name,"HW-DEV",
                                     clock_monitor=ClockMonitor(self.at,float(self.at)))
            result = service.process(RFIDInput(uid, uid, self.at, float(self.at),"HID"),action=action)
        self.assertEqual((result.outcome,result.reason),(outcome,reason))
        self.assertEqual(result.employee_id,"hw-"+employee if employee else None)
        self.tick()

    def pair(self, key, employee, *, auto=False):
        self.tag(key,"AUTO" if auto else "CHECK_IN","CHECK_IN",employee=employee)
        self.tag(key,"AUTO" if auto else "CHECK_OUT","CHECK_OUT",employee=employee)

    def check(self, step):
        return verify(self.run,step,confirm=True,base=self.base)

    def test_prepare_separate_fixture_and_manifest(self):
        other = prepare(UIDS,base=self.base)
        self.assertNotEqual(other,self.run)
        self.assertEqual(collect(self.run,base=self.base)["cards"],{"X":"ENABLED"})
        self.assertTrue(all(uid not in (self.run/MANIFEST).read_text() for uid in UIDS.values()))
        self.assertFalse((self.run/RECEIPT).exists())
        self.assertEqual(json.loads((self.run/CONFIG_NAME).read_text()),config_for(self.run.name))
        for uids in (dict(UIDS,B=UIDS["A"]),dict(UIDS,A="123456"),dict(UIDS,C="ABC-123")):
            with self.assertRaises((AcceptanceError,RfidCardValidationError)):
                prepare(uids,base=self.base)

    def test_refuse_nonfixture_config_and_hardlink(self):
        with self.assertRaises(AcceptanceError):
            open_fixture(self.base,base=self.base)
        with self.assertRaises(AcceptanceError):
            open_fixture(self.db,base=self.base)
        config = self.run / CONFIG_NAME
        original = config.read_text()
        config.write_text(original.replace(DB_NAME,"attendance.db"))
        with self.assertRaises(AcceptanceError):
            collect(self.run,base=self.base)
        config.write_text(original)
        link = self.base/"other.db"
        try:
            link.hardlink_to(self.db)
        except OSError:
            self.skipTest("filesystem does not support hard links")
        with self.assertRaises(AcceptanceError):
            collect(self.run,base=self.base)

    def test_checkpoints_do_not_advance_without_confirmation_or_on_failure(self):
        self.auth()
        with self.assertRaises(AcceptanceError):
            self.check(2)
        with self.assertRaises(AcceptanceError):
            self.check(1)
        self.card("A")
        verify(self.run,1,base=self.base)
        self.assertFalse((self.run/RECEIPT).exists())
        self.check(1)
        with self.assertRaises(AcceptanceError):
            self.check(1)
        self.card("B") # unexpected early registration must be detected
        with self.assertRaises(AcceptanceError):
            self.check(2)
        self.assertEqual(json.loads((self.run/RECEIPT).read_text())["step"],1)

    def test_wrong_uid_and_extra_event_detected(self):
        self.auth()
        self.cards.register(RfidCardInput(UIDS["B"],"HW-A"))
        with self.assertRaisesRegex(AcceptanceError,"UID"):
            self.check(1)

    def test_extra_scan_detected_even_without_attendance_record(self):
        self.auth()
        self.card("A")
        self.check(1)
        self.tag("C","CHECK_IN","UNREGISTERED","CARD_NOT_FOUND")
        with self.assertRaises(AcceptanceError):
            self.check(2)

    def test_v8_fixture_both_deployment_preflights(self):
        root = Path(__file__).resolve().parents[1]
        for entry in ("cli_entry.py","attendance_gui_entry.py"):
            with self.subTest(entry=entry):
                result = subprocess.run([sys.executable,str(root/entry),"--config",
                    str(self.run/CONFIG_NAME),"--check"],cwd=root,capture_output=True,timeout=30)
                self.assertEqual(result.returncode,0,
                                 result.stdout.decode(errors="replace")+result.stderr.decode(errors="replace"))
        self.assertEqual(collect(self.run,base=self.base)["events"],[])

    def test_all_25_checkpoints_on_real_v8_services(self):
        auth = self.auth()
        # 01–03 register, exact UID, duplicate rejection
        a = self.card("A")
        self.check(1); self.check(2)
        with self.assertRaises(DuplicateCardUID):
            self.cards.register(RfidCardInput(UIDS["A"],"HW-DUP"))
        self.check(3)
        # 04–08 assign, explicit GUI directions, unregistered/unassigned
        b = self.card("B")
        first = self.cards.assign(a.card_id,"hw-A")
        self.check(4)
        self.tag("A","CHECK_IN","CHECK_IN",employee="A"); self.check(5)
        self.tag("A","CHECK_OUT","CHECK_OUT",employee="A"); original = self.check(6)["completed"]
        self.tag("C","CHECK_IN","UNREGISTERED","CARD_NOT_FOUND"); self.check(7)
        self.tag("B","CHECK_IN","INACTIVE","CARD_UNASSIGNED"); self.check(8)
        # 09–12 duplicate assignment; return, revoked card denial
        with self.assertRaises(CardAssignmentError):
            self.cards.assign(a.card_id,"hw-B")
        self.check(9)
        with self.assertRaises(CardAssignmentError):
            self.cards.assign(b.card_id,"hw-A")
        self.check(10)
        self.cards.revoke(a.card_id,expected_assignment_id=first.assignment_id,reason="STEP20 return")
        self.check(11)
        self.tag("A","CHECK_IN","INACTIVE","CARD_UNASSIGNED"); self.check(12)
        # 13–14 deliberately exercise the direct atomic reassign action too.
        again = self.cards.assign(a.card_id,"hw-A")
        second = self.cards.reassign(a.card_id,"hw-B",expected_assignment_id=again.assignment_id,
                                     reason="STEP20 transfer")
        self.assertNotEqual(second.assignment_id,first.assignment_id)
        self.pair("A","B"); self.check(13)
        self.assertTrue(original.items() <= self.check(14)["completed"].items())
        # 15–16 temporary disabled state retains assignment; CLI AUTO also works.
        a = self.cards.set_status(a.card_id,"DISABLED",expected=a)
        self.tag("A","CHECK_IN","INACTIVE","CARD_DISABLED"); self.check(15)
        a = self.cards.set_status(a.card_id,"ENABLED",expected=a)
        self.pair("A","B",auto=True); self.check(16)
        # 17–19 incident, forced return, replacement with physical spare.
        lost = self.cards.report_incident(a.card_id,"LOST",expected=a,
            expected_assignment_id=second.assignment_id,reason="STEP20 lost")
        self.tag("A","CHECK_IN","INACTIVE","CARD_LOST"); self.check(17)
        c,d = self.card("C"), self.card("D")
        ca = self.cards.assign(c.card_id,"hw-C")
        da = self.cards.assign(d.card_id,"hw-D")
        self.cards.report_incident(c.card_id,"DAMAGED",expected=c,
            expected_assignment_id=ca.assignment_id,reason="STEP20 damage")
        self.cards.report_incident(d.card_id,"DEFECTIVE",expected=d,
            expected_assignment_id=da.assignment_id,reason="STEP20 defect")
        self.tag("C","CHECK_IN","INACTIVE","CARD_DAMAGED")
        self.tag("D","CHECK_IN","INACTIVE","CARD_DEFECTIVE"); self.check(18)
        self.cards.replace_incident(a.card_id,expected=self.cards.get(a.card_id),
            expected_incident_id=lost.incident_id,expected_replacement=b)
        self.pair("B","B"); self.check(19)
        # 20 retiree rejection
        with self.assertRaises(CardAssignmentError):
            self.cards.assign("hw-spare","hw-R")
        self.check(20)
        # 21–22 real lock primitive and capture; no production root lock.
        with patch("app.gui.card_registration.ROOT",self.base):
            lock = RegistrationLock(self.db,self.run/CONFIG_NAME)
            with instance_lock(lock.paths[-1]):
                with self.assertRaises(AlreadyRunning):
                    lock.acquire()
            lock.acquire()
            try:
                for path in lock.paths:
                    with self.assertRaises(AlreadyRunning),instance_lock(path):
                        pass
                self.scan_registration("A") # no save
                self.check(21)
            finally:
                lock.close()
            with instance_lock(lock.paths[-1]):
                self.pair("B","B")
        self.check(22)
        # 23 actual abort of audit INSERT on an independent temp DB.
        self.check(23)
        # 24 audit event filters / masking / permissions
        viewer = AdminAuditQueryService(self.access)
        for reason,count in expected(24)["audit"].items():
            page = viewer.load(AuditQuery(action=reason))
            self.assertEqual(len(page.rows),count,reason)
            for uid in UIDS.values():
                self.assertNotIn(uid,str(page.rows))
        other = self.access.register_additional_admin("test-manager","test manager",PW,PW)
        # Role registration defaults may vary; ensure active before login.
        self.access.set_admin_active(other.admin_id,is_active=True)
        other_auth = AuthService(self.db,config_for(self.run.name)["branch_code"],require_role_schema=True)
        other_access = AdminSessionAccess(other_auth,other_auth.login("test-manager",PW))
        try:
            with self.assertRaises(AdminPermissionDenied):
                AdminAuditQueryService(other_access).load(AuditQuery())
        finally:
            other_auth.logout()
        self.check(24)
        # 25 reopen DB / new auth session; exact persisted state
        auth.logout()
        new_auth = AuthService(self.db,config_for(self.run.name)["branch_code"],require_role_schema=True)
        new_access = AdminSessionAccess(new_auth,new_auth.login("test-owner",PW))
        try:
            self.assertEqual(RfidCardService(new_access).current_for_employee("hw-B").card_id,b.card_id)
            final = self.check(25)
            self.assertEqual(final["records"],[["A","COMPLETED"]]+[["B","COMPLETED"]]*4)
            self.assertEqual(len(final["events"]),17)
            self.assertEqual(json.loads((self.run/RECEIPT).read_text())["verified_steps"],list(range(1,26)))
        finally:
            new_auth.logout()

    def test_rollback_probe(self):
        rollback_probe()


if __name__ == "__main__":
    unittest.main()
