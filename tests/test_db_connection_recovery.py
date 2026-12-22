"""Regression tests for Windows SQLite connection-time WAL truncate retry.

The Windows OS race itself is not reproduced here; inject the exact extended
result code into the connection path and verify fail-closed behavior.
"""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import app.database.connection as database


def sqlite_error(code, name="fixture"):
    exc = sqlite3.OperationalError(name)
    exc.sqlite_errorcode = code
    exc.sqlite_errorname = name
    return exc


class ConnectionRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rfid-wal-connection-")
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "attendance.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA user_version=1")
            conn.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO records(value) VALUES('committed')")
            conn.commit()
        self.truncate = sqlite_error(sqlite3.SQLITE_IOERR_TRUNCATE, "SQLITE_IOERR_TRUNCATE")

    def test_windows_truncate_retries_connection_only(self):
        real_open = database._open_once
        failures = iter((self.truncate, self.truncate))
        def open_after_two_failures(*args, **kwargs):
            failure = next(failures, None)
            if failure is not None:
                raise failure
            return real_open(*args, **kwargs)
        with patch.object(database, "_IS_WINDOWS", True), \
                patch.object(database, "sleep") as pause, \
                patch.object(database, "_open_once",
                             side_effect=open_after_two_failures) as attempt:
            with closing(database.get_connection(self.db)) as conn:
                self.assertEqual(conn.execute("SELECT value FROM records").fetchone()[0],
                                 "committed")
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual([c.args[0] for c in pause.call_args_list], [0.05, 0.1])

    def test_failed_initialization_closes_before_reopening(self):
        original_connect = sqlite3.connect
        bad = Mock()
        def execute(sql):
            if sql == "PRAGMA synchronous = FULL":
                raise self.truncate
            return Mock()
        bad.execute.side_effect = execute
        def connect(*args, **kwargs):
            if not bad.close.called:
                return bad
            return original_connect(*args, **kwargs)
        with patch.object(database, "_IS_WINDOWS", True), \
                patch.object(database, "sleep") as pause, \
                patch.object(database.sqlite3, "connect", side_effect=connect) as opens:
            with closing(database.get_connection(self.db)) as conn:
                self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 2)
        bad.close.assert_called_once_with()
        self.assertEqual(opens.call_count, 2)
        pause.assert_called_once_with(0.05)

    def test_read_only_first_real_read_is_retried_without_relaxing_mode(self):
        original_connect = sqlite3.connect
        bad = Mock()
        def execute(sql):
            if sql == "PRAGMA user_version":
                raise self.truncate
            return Mock()
        bad.execute.side_effect = execute
        def connect(*args, **kwargs):
            if not bad.close.called:
                return bad
            return original_connect(*args, **kwargs)
        with patch.object(database, "_IS_WINDOWS", True), \
                patch.object(database, "sleep") as pause, \
                patch.object(database.sqlite3, "connect", side_effect=connect) as opens:
            with closing(database.get_connection(self.db, read_only=True)) as conn:
                self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT value FROM records").fetchone()[0],
                                 "committed")
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("INSERT INTO records(value) VALUES('forbidden')")
        self.assertEqual(opens.call_count, 2)
        self.assertTrue(all(call.args[0].endswith("?mode=ro") for call in opens.call_args_list))
        bad.close.assert_called_once()
        pause.assert_called_once_with(0.05)

    def test_truncate_retry_has_limit_and_rethrows_exact_error(self):
        with patch.object(database, "_IS_WINDOWS", True), \
                patch.object(database, "sleep") as pause, \
                patch.object(database, "_open_once", side_effect=self.truncate) as attempt:
            with self.assertRaises(sqlite3.OperationalError) as raised:
                database.get_connection(self.db)
        self.assertIs(raised.exception, self.truncate)
        self.assertEqual(attempt.call_count, 8)
        self.assertEqual(pause.call_count, 7)
        self.assertAlmostEqual(sum(c.args[0] for c in pause.call_args_list), 3.0)

    def test_no_retry_for_other_extended_errors_or_non_windows(self):
        cases = [(True, sqlite3.SQLITE_IOERR), (True, sqlite3.SQLITE_IOERR_WRITE),
                 (True, sqlite3.SQLITE_BUSY), (True, sqlite3.SQLITE_CORRUPT),
                 (True, sqlite3.SQLITE_READONLY), (False, sqlite3.SQLITE_IOERR_TRUNCATE)]
        for windows, code in cases:
            with self.subTest(windows=windows, code=code):
                exc = sqlite_error(code)
                with patch.object(database, "_IS_WINDOWS", windows), \
                        patch.object(database, "sleep") as pause, \
                        patch.object(database, "_open_once", side_effect=exc) as attempt:
                    with self.assertRaises(sqlite3.OperationalError) as raised:
                        database.get_connection(self.db)
                self.assertIs(raised.exception, exc)
                attempt.assert_called_once()
                pause.assert_not_called()

    def test_missing_db_never_created_or_retried(self):
        missing = self.db.parent / "missing.db"
        with patch.object(database, "_IS_WINDOWS", True), \
                patch.object(database, "sleep") as pause, \
                patch.object(database, "_open_once") as attempt:
            with self.assertRaises(FileNotFoundError):
                database.get_connection(missing)
        self.assertFalse(missing.exists())
        attempt.assert_not_called()
        pause.assert_not_called()

    def test_error_after_returned_connection_is_not_replayed(self):
        with patch.object(database, "_IS_WINDOWS", True), \
                patch.object(database, "sleep") as pause, \
                patch.object(database, "_open_once", wraps=database._open_once) as attempt:
            with closing(database.get_connection(self.db)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO records(value) VALUES('not committed')")
                conn.rollback()
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("INSERT INTO records(id,value) VALUES(1,'duplicate')")
        attempt.assert_called_once()
        pause.assert_not_called()
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT value FROM records").fetchall(), [("committed",)])


if __name__ == "__main__":
    unittest.main()
