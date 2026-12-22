import unittest
from app.infrastructure.duplicate_guard import DuplicateGuard
from app.services.attendance_policy import session_review_reason
from app.services.attendance_service import AttendanceService
from app.infrastructure.system_clock import ClockMonitor
import test_attendance_service as fixtures

class PolicyTests(unittest.TestCase):
    def test_boundary(self):
        self.assertIsNone(session_review_reason('OPEN',57600,57600))
        self.assertEqual(session_review_reason('OPEN',57601,57600),'SESSION_REQUIRES_REVIEW')
    def test_review(self):
        self.assertEqual(session_review_reason('REVIEW',3600,57600),'SESSION_REQUIRES_REVIEW')
    def test_guard_isolation(self):
        g=DuplicateGuard(); g.remember(('b','e'),10)
        self.assertTrue(g.is_duplicate(('b','e'),12,3))
        self.assertFalse(g.is_duplicate(('b','other'),12,3))
        self.assertFalse(g.is_duplicate(('b','e'),13,3))

class IntegrationTests(unittest.TestCase):
    setUp=fixtures.ServiceTests.setUp
    tearDown=fixtures.ServiceTests.tearDown
    tag=fixtures.ServiceTests.tag
    count=fixtures.ServiceTests.count
    def test_sliding(self):
        self.tag()
        for t in range(1,11): self.assertEqual(self.tag(t).outcome,'DUPLICATE')
        self.assertEqual(self.tag(13).outcome,'CHECK_OUT')
    def test_restart(self):
        self.tag(); self.tag(2)
        self.service=AttendanceService(self.db,'b','d',clock_monitor=ClockMonitor(self.scan.tagged_at+4,5.0))
        self.assertEqual(self.tag(4).outcome,'DUPLICATE')
        self.assertEqual(self.tag(7).outcome,'CHECK_OUT')
    def test_forward_clock(self):
        self.tag(); self.assertEqual(self.tag(3600,received_monotonic=2).outcome,'REVIEW')
    def test_exact_maximum(self):
        self.tag(); self.assertEqual(self.tag(57600).outcome,'CHECK_OUT')
    def test_invalid_setting(self):
        self.db.execute("UPDATE app_settings SET value_json='0' WHERE setting_key='duplicate_window_seconds'")
        with self.assertRaises(RuntimeError): self.tag()
        self.assertEqual(self.count('attendance_events'),0)
