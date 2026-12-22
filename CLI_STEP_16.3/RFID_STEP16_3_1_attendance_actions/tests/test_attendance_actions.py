"""STEP 16.3.1: real SQLite tests for explicit attendance intent and legacy AUTO.

All writes target a fresh temporary schema-v1 DB. No operating attendance.db is
opened or modified. Clocks are deterministic and no RFID hardware is required.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch
import sqlite3
import tempfile
import unittest

from app.database.connection import get_connection
from app.infrastructure.system_clock import ClockMonitor
from app.models.exceptions import PostCommitStateError
from app.models.rfid_input import RFIDInput
from app.services.attendance_service import AttendanceService
from app.cli.error_handler import log_result
from attendance_cli import run

ROOT = Path(__file__).resolve().parents[1]
T = int(datetime(2026, 12, 19, 14, 50, tzinfo=timezone.utc).timestamp())  # 23:50 KST
UID = '0001234567'
UID2 = '0007654321'


class AttendanceActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='rfid-action-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'isolated.db'
        with closing(sqlite3.connect(self.path)) as init:
            init.executescript((ROOT / 'app/database/schema_v1.sql').read_text(encoding='utf-8'))
            init.executescript('''
                INSERT INTO branches(branch_id,branch_code,name) VALUES ('b','BR','Test');
                INSERT INTO devices(device_id,branch_id,device_code,name) VALUES ('d','b','DEV','Test');
                INSERT INTO admin_users(admin_id,username,password_hash,display_name) VALUES ('a','a','TEST','Test');
                INSERT INTO employees(employee_id,branch_id,employee_code,name,hired_on) VALUES
                    ('e','b','E001','Test employee','2020-01-01'),
                    ('e2','b','E002','Test second employee','2020-01-01');
                INSERT INTO rfid_cards(card_id,branch_id,uid,card_number,status) VALUES
                    ('c','b','0001234567','001','ENABLED'),
                    ('c2','b','0007654321','002','ENABLED'),
                    ('c3','b','0000000003','003','ENABLED'),
                    ('c4','b','0000000004','004','DISABLED');
                INSERT INTO card_assignments(assignment_id,branch_id,card_id,employee_id,assigned_at,assigned_by) VALUES
                    ('as','b','c','e',100,'a'), ('as2','b','c2','e2',100,'a');
            ''')
        self.db = get_connection(self.path)
        self.addCleanup(self.db.close)
        self.service = self.new_service()

    def new_service(self, offset=0, conn=None):
        return AttendanceService(self.db if conn is None else conn, 'b', 'd',
                                 clock_monitor=ClockMonitor(T + offset, 100.0 + offset))

    def scan(self, offset=0, uid=UID, **changes):
        return replace(RFIDInput(uid, uid, T + offset, 100.0 + offset, 'HID'), **changes)

    def tag(self, action, offset=0, uid=UID, **changes):
        return self.service.process(self.scan(offset, uid, **changes), action=action)

    def rows(self):
        return [tuple(r) for r in self.db.execute('SELECT * FROM attendance_records ORDER BY record_id')]

    def event_count(self):
        return self.db.execute('SELECT count(*) FROM attendance_events').fetchone()[0]

    def events(self):
        return [tuple(r) for r in self.db.execute(
            'SELECT outcome,reason FROM attendance_events ORDER BY rowid')]

    def assert_result(self, result, outcome, reason=None):
        self.assertEqual((result.outcome, result.reason), (outcome, reason))
        saved = self.db.execute('SELECT * FROM attendance_events WHERE event_id=?', (result.event_id,)).fetchone()
        self.assertIsNotNone(saved)
        self.assertEqual((saved['outcome'], saved['reason'], saved['tagged_at'], saved['clock_quality']),
                         (outcome, reason, result.tagged_at, result.clock_quality))
        self.assertFalse(self.db.in_transaction)

    def test_check_in_opens_one_record_and_links_event(self):
        r = self.tag('CHECK_IN')
        self.assert_result(r, 'CHECK_IN')
        self.assertEqual(r.employee_id, 'e')
        self.assertEqual(r.employee_name, 'Test employee')
        row = self.db.execute('SELECT * FROM attendance_records').fetchone()
        self.assertEqual((row['record_id'], row['check_in_event_id'], row['status'], row['work_date']),
                         (r.record_id, r.event_id, 'OPEN', '2026-12-19'))
        self.assertIsNone(row['check_out_at'])
        self.assertEqual(len(self.rows()), 1)

    def test_check_out_closes_same_record_and_links_event(self):
        a = self.tag('CHECK_IN')
        b = self.tag('CHECK_OUT', 3600)
        self.assert_result(b, 'CHECK_OUT')
        self.assertEqual(a.record_id, b.record_id)
        row = self.db.execute('SELECT * FROM attendance_records').fetchone()
        self.assertEqual((row['check_in_at'], row['check_out_at'], row['check_out_event_id'], row['status'], row['revision']),
                         (T, T+3600, b.event_id, 'COMPLETED', 2))
        self.assertEqual(len(self.rows()), 1)

    def test_already_working_never_closes_even_after_debounce_window(self):
        a = self.tag('CHECK_IN')
        before = self.rows()
        r = self.tag('CHECK_IN', 3600)
        self.assert_result(r, 'REVIEW', 'ALREADY_CHECKED_IN')
        self.assertEqual((r.employee_id, r.record_id), ('e', a.record_id))
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.events(), [('CHECK_IN', None), ('REVIEW','ALREADY_CHECKED_IN')])

    def test_checkout_without_open_session_never_opens_record(self):
        r = self.tag('CHECK_OUT')
        self.assert_result(r, 'REVIEW', 'NO_OPEN_SESSION')
        self.assertIsNone(r.record_id)
        self.assertEqual(r.employee_id, 'e')
        self.assertEqual(self.rows(), [])

    def test_repeated_checkout_after_window_does_not_create_checkin(self):
        self.tag('CHECK_IN')
        self.tag('CHECK_OUT', 3600)
        before = self.rows()
        for offset in (3603, 3610, 7200):
            self.assert_result(self.tag('CHECK_OUT', offset), 'REVIEW', 'NO_OPEN_SESSION')
            self.assertEqual(self.rows(), before)
        self.assertEqual(self.event_count(), 5)

    def test_explicit_new_checkin_after_checkout_is_allowed(self):
        self.tag('CHECK_IN')
        b = self.tag('CHECK_OUT', 3600)
        c = self.tag('CHECK_IN', 7200)
        self.assert_result(c, 'CHECK_IN')
        self.assertNotEqual(b.record_id, c.record_id)
        self.assertEqual(len(self.rows()), 2)

    def test_wrong_initial_choice_does_not_block_immediate_correction(self):
        self.assert_result(self.tag('CHECK_OUT'), 'REVIEW', 'NO_OPEN_SESSION')
        self.assert_result(self.tag('CHECK_IN', 1), 'CHECK_IN')
        self.assertEqual(len(self.rows()), 1)

    def test_wrong_checkin_does_not_extend_debounce(self):
        self.tag('CHECK_IN')
        self.assert_result(self.tag('CHECK_IN', 3600), 'REVIEW', 'ALREADY_CHECKED_IN')
        self.assert_result(self.tag('CHECK_OUT', 3601), 'CHECK_OUT')
        self.assertEqual(len(self.rows()), 1)

    def test_duplicate_same_action_keeps_open(self):
        self.tag('CHECK_IN')
        before = self.rows()
        self.assert_result(self.tag('CHECK_IN', 2), 'DUPLICATE', 'RECENT_TRANSITION')
        self.assertEqual(self.rows(), before)

    def test_duplicate_even_if_opposite_action_selected_and_sliding_window(self):
        self.tag('CHECK_IN')
        before = self.rows()
        for offset in (1, 3, 5):
            self.assert_result(self.tag('CHECK_OUT', offset), 'DUPLICATE', 'RECENT_TRANSITION')
            self.assertEqual(self.rows(), before)
        self.assert_result(self.tag('CHECK_OUT', 8), 'CHECK_OUT')  # exactly 3s after last duplicate

    def test_duplicate_after_checkout_preserves_completed_row(self):
        self.tag('CHECK_IN')
        self.tag('CHECK_OUT', 3600)
        before = self.rows()
        self.assert_result(self.tag('CHECK_IN', 3601), 'DUPLICATE', 'RECENT_TRANSITION')
        self.assertEqual(self.rows(), before)

    def test_duplicate_survives_service_restart(self):
        self.tag('CHECK_IN')
        before = self.rows()
        self.service = self.new_service(2)
        self.assert_result(self.tag('CHECK_OUT', 2), 'DUPLICATE', 'RECENT_TRANSITION')
        self.assertEqual(self.rows(), before)
        self.service = self.new_service(5)
        self.assert_result(self.tag('CHECK_OUT', 5), 'CHECK_OUT')

    def test_other_employee_does_not_share_debounce(self):
        self.assert_result(self.tag('CHECK_IN', 0, UID), 'CHECK_IN')
        self.assert_result(self.tag('CHECK_IN', 1, UID2), 'CHECK_IN')
        self.assert_result(self.tag('CHECK_OUT', 3600, UID), 'CHECK_OUT')
        self.assert_result(self.tag('CHECK_OUT', 3601, UID2), 'CHECK_OUT')
        self.assertEqual(len(self.rows()), 2)

    def test_checkout_crosses_midnight_preserves_original_work_date(self):
        a = self.tag('CHECK_IN')
        b = self.tag('CHECK_OUT', 2*3600)
        self.assert_result(b, 'CHECK_OUT')
        row = self.db.execute('SELECT * FROM attendance_records').fetchone()
        self.assertEqual((a.record_id, b.record_id, row['work_date']), (row['record_id'], row['record_id'], '2026-12-19'))
        self.assertEqual(row['check_out_at']-row['check_in_at'], 7200)

    def test_exact_session_maximum_is_allowed(self):
        self.tag('CHECK_IN')
        self.assert_result(self.tag('CHECK_OUT', 57600), 'CHECK_OUT')

    def test_overlong_session_never_auto_closes_in_either_explicit_mode(self):
        self.tag('CHECK_IN')
        before = self.rows()
        self.assert_result(self.tag('CHECK_OUT', 57601), 'REVIEW', 'SESSION_REQUIRES_REVIEW')
        self.assert_result(self.tag('CHECK_IN', 57605), 'REVIEW', 'SESSION_REQUIRES_REVIEW')
        self.assertEqual(self.rows(), before)

    def test_review_session_stays_unmodified(self):
        self.tag('CHECK_IN')
        self.db.execute("UPDATE attendance_records SET status='REVIEW',review_reason='fixture'")
        before = self.rows()
        self.assert_result(self.tag('CHECK_OUT', 3600), 'REVIEW', 'SESSION_REQUIRES_REVIEW')
        self.assert_result(self.tag('CHECK_IN', 3604), 'REVIEW', 'SESSION_REQUIRES_REVIEW')
        self.assertEqual(self.rows(), before)

    def test_clock_reversal_and_persistent_hold_precede_requested_action(self):
        self.tag('CHECK_IN')
        before = self.rows()
        r = self.tag('CHECK_OUT', -1)
        self.assertEqual((r.outcome, r.clock_quality), ('REVIEW', 'SUSPECT'))
        self.assertEqual(self.rows(), before)
        self.service = self.new_service(3600)
        r2 = self.tag('CHECK_OUT', 3600)
        self.assertEqual((r2.outcome,r2.clock_quality,r2.reason), ('REVIEW','SUSPECT',r.reason))
        self.assertEqual(self.rows(), before)

    def test_manual_test_cannot_open_or_close(self):
        self.assert_result(self.tag('CHECK_IN', input_source='MANUAL_TEST'), 'REVIEW', 'MANUAL_TEST_ONLY')
        self.assertEqual(self.rows(), [])
        self.tag('CHECK_IN', 10)
        before = self.rows()
        self.assert_result(self.tag('CHECK_OUT', 3600, input_source='MANUAL_TEST'), 'REVIEW', 'MANUAL_TEST_ONLY')
        self.assertEqual(self.rows(), before)

    def test_unknown_invalid_unassigned_disabled_cards_still_rejected(self):
        cases = [
            ('CHECK_IN', 0, '999999', {}, 'UNREGISTERED', 'CARD_NOT_FOUND'),
            ('CHECK_OUT', 1, '999999', {}, 'UNREGISTERED', 'CARD_NOT_FOUND'),
            ('CHECK_IN', 2, 'bad!', {'normalized_uid': None, 'reason': 'INVALID_UID_FORMAT'}, 'INVALID', 'INVALID_UID_FORMAT'),
            ('CHECK_OUT', 3, '0000000003', {}, 'INACTIVE', 'CARD_UNASSIGNED'),
            ('CHECK_IN', 4, '0000000004', {}, 'INACTIVE', 'CARD_DISABLED'),
        ]
        for action, offset, uid, kw, outcome, reason in cases:
            with self.subTest(action=action, uid=uid):
                self.assert_result(self.tag(action, offset, uid, **kw), outcome, reason)
        self.assertEqual(self.rows(), [])

    def test_inactive_device_never_transitions(self):
        self.db.execute("UPDATE devices SET is_active=0 WHERE device_id='d'")
        self.assert_result(self.tag('CHECK_IN'), 'INACTIVE', 'DEVICE_INACTIVE')
        self.assert_result(self.tag('CHECK_OUT', 4), 'INACTIVE', 'DEVICE_INACTIVE')
        self.assertEqual(self.rows(), [])

    def test_outside_employment_never_transitions(self):
        self.db.execute("UPDATE employees SET hired_on='2027-01-01' WHERE employee_id='e'")
        self.assert_result(self.tag('CHECK_IN'), 'INACTIVE', 'OUTSIDE_EMPLOYMENT')
        self.assert_result(self.tag('CHECK_OUT', 4), 'INACTIVE', 'OUTSIDE_EMPLOYMENT')
        self.assertEqual(self.rows(), [])

    def test_invalid_action_fails_before_clock_db_or_fallback(self):
        with patch.object(self.service.clock, 'inspect', wraps=self.service.clock.inspect) as inspect:
            for action in (None, '', 'IDLE', 'check_in', 'CHECKIN', 1, [], {}):
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'Invalid attendance action'):
                    self.tag(action)
                self.assertFalse(self.db.in_transaction)
            inspect.assert_not_called()
        self.assertEqual(self.events(), [])
        self.assertEqual(self.rows(), [])
        self.assert_result(self.tag('CHECK_IN'), 'CHECK_IN')

    def test_caller_transaction_not_committed_or_rolled_back(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            with self.assertRaisesRegex(RuntimeError, 'own transaction'):
                self.tag('CHECK_IN')
            self.assertTrue(self.db.in_transaction)
            self.assertEqual(self.event_count(), 0)
        finally:
            self.db.rollback()

    def test_open_failure_rolls_back_both_event_and_record(self):
        self.db.execute("CREATE TRIGGER test_fail_open BEFORE INSERT ON attendance_records BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.tag('CHECK_IN')
        self.assertEqual((self.events(), self.rows()), ([], []))
        self.assertFalse(self.db.in_transaction)
        self.db.execute('DROP TRIGGER test_fail_open')
        self.assert_result(self.tag('CHECK_IN', 1), 'CHECK_IN')

    def test_close_failure_rolls_back_both_event_and_record(self):
        self.tag('CHECK_IN')
        before = self.rows()
        self.db.execute("CREATE TRIGGER test_fail_close BEFORE UPDATE ON attendance_records BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.tag('CHECK_OUT', 3600)
        self.assertEqual(self.events(), [('CHECK_IN',None)])
        self.assertEqual(self.rows(), before)
        self.assertFalse(self.db.in_transaction)
        self.db.execute('DROP TRIGGER test_fail_close')
        self.assert_result(self.tag('CHECK_OUT', 3601), 'CHECK_OUT')

    def test_post_commit_failure_does_not_rollback_or_invite_replay(self):
        with patch.object(self.service.guard, 'remember', side_effect=RuntimeError('fixture')):
            with self.assertRaises(PostCommitStateError) as error:
                self.tag('CHECK_IN')
        self.assert_result(error.exception.result, 'CHECK_IN')
        before = self.rows()
        self.service = self.new_service(3600)
        self.assert_result(self.tag('CHECK_IN', 3600), 'REVIEW', 'ALREADY_CHECKED_IN')
        self.assertEqual(self.rows(), before)

    def test_legacy_auto_default_and_explicit_auto_can_toggle(self):
        a = self.service.process(self.scan())
        b = self.tag('AUTO', 3600)
        c = self.service.process(self.scan(7200))
        self.assertEqual([a.outcome, b.outcome, c.outcome], ['CHECK_IN','CHECK_OUT','CHECK_IN'])
        self.assertEqual(a.record_id, b.record_id)
        self.assertEqual(len(self.rows()), 2)

    def test_legacy_cli_run_still_toggles_with_real_service(self):
        lines, sounds = [], []
        reader = Mock(side_effect=[UID, UID, EOFError()])
        def player(outcome, **kwargs):
            self.assertFalse(self.db.in_transaction)
            sounds.append(outcome)
            return True
        with patch('app.infrastructure.rfid_reader.capture_clock', side_effect=[(T,100.0),(T+3600,3700.0)]):
            code = run(self.db, 'BR', 'DEV', source='HID', reader=reader, emit=lines.append,
                       player=player, clock_monitor=ClockMonitor(T,100.0))
        self.assertEqual((code, sounds), (0,['CHECK_IN','CHECK_OUT']))
        self.assertTrue(any('출근 완료' in line for line in lines))
        self.assertTrue(any('퇴근 완료' in line for line in lines))
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.events(), [('CHECK_IN',None),('CHECK_OUT',None)])

    def test_new_rejection_reasons_allowed_in_redacted_file_log(self):
        out = self.tag('CHECK_OUT')
        self.tag('CHECK_IN', 1)
        again = self.tag('CHECK_IN', 3600)
        for result, reason in ((out,'NO_OPEN_SESSION'),(again,'ALREADY_CHECKED_IN')):
            logger = Mock()
            log_result(logger,result,1)
            fields = logger.warning.call_args.args
            self.assertEqual(fields[-1], reason)
            logged = fields[0] % fields[1:]
            for private in (UID,'Test employee'):
                self.assertNotIn(private, logged)

    def parallel(self, action, offset):
        """Two independent connections; same instant/UID to avoid clock reversal."""
        gate = Barrier(2, timeout=10)
        def task():
            with closing(get_connection(self.path)) as conn:
                service = self.new_service(offset, conn)
                gate.wait()
                return service.process(self.scan(offset), action=action)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(task) for _ in range(2)]
            return [job.result(timeout=20) for job in jobs]

    def test_concurrent_explicit_checkins_allow_only_one_open_row(self):
        results = self.parallel('CHECK_IN',0)
        self.assertCountEqual([r.outcome for r in results], ['CHECK_IN','DUPLICATE'])
        row = self.db.execute('SELECT * FROM attendance_records').fetchone()
        self.assertEqual((row['status'],row['check_out_at']), ('OPEN',None))
        self.assertEqual((len(self.rows()), self.event_count()),(1,2))

    def test_concurrent_explicit_checkouts_cannot_reopen_closed_session(self):
        self.tag('CHECK_IN')
        results = self.parallel('CHECK_OUT',3600)
        self.assertCountEqual([r.outcome for r in results], ['CHECK_OUT','DUPLICATE'])
        row = self.db.execute('SELECT * FROM attendance_records').fetchone()
        self.assertEqual((row['status'],row['check_out_at']), ('COMPLETED',T+3600))
        self.assertEqual((len(self.rows()),self.event_count()),(1,3))
        self.assertEqual(self.db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.assertEqual(self.db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(self.db.execute('PRAGMA user_version').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
