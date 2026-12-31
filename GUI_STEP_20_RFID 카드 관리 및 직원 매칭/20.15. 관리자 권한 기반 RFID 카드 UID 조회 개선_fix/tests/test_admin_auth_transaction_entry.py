"""Auth write entry regression: real temporary DB, injected transient errors."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from app.database.connection import get_connection
from app.models.auth import AuthUnavailable, AdminPermissionDenied, SuperAdminProtected
from app.services import auth_service
from app.services.admin_session_access import AdminSessionAccess
from test_admin_login import DbCase, PASSWORD, NEW_PASSWORD


def sqlite_error(code):
    error = sqlite3.OperationalError("private fixture detail")
    error.sqlite_errorcode = code
    return error


class FailedBegin:
    def __init__(self, connection, error):
        self.connection = connection
        self.error = error
        self.closed = False

    def execute(self, sql, *args):
        if sql == "BEGIN IMMEDIATE":
            raise self.error
        return self.connection.execute(sql, *args)

    def close(self):
        self.connection.close()
        self.closed = True


class CommitFailure:
    def __init__(self, connection, error):
        self.connection = connection
        self.error = error

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def commit(self):
        raise self.error


class AuthEntryTests(DbCase):
    def change_branch(self):
        with self.auth._db_connection(write=True) as repo:
            repo.conn.execute("UPDATE branches SET name='changed' WHERE branch_id='b'")

    def test_busy_open_retried_and_operation_runs_once(self):
        error = sqlite_error(sqlite3.SQLITE_BUSY)
        calls = []
        def connect(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise error
            return get_connection(*args, **kwargs)
        with patch.object(auth_service, "get_connection", side_effect=connect), \
                patch.object(auth_service.time, "sleep") as pause:
            self.change_branch()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls, [{"read_only": False}]*2)
        pause.assert_called_once_with(0.05)
        self.assertEqual(self.query("SELECT name FROM branches"), [("changed",)])

    def test_busy_begin_closes_failed_handle_before_retry(self):
        failed = FailedBegin(get_connection(self.db), sqlite_error(sqlite3.SQLITE_BUSY_RECOVERY))
        def connect(*args, **kwargs):
            if not failed.closed:
                return failed
            return get_connection(*args, **kwargs)
        with patch.object(auth_service, "get_connection", side_effect=connect) as opens, \
                patch.object(auth_service.time, "sleep") as pause:
            self.change_branch()
        self.assertTrue(failed.closed)
        self.assertEqual(opens.call_count, 2)
        pause.assert_called_once_with(0.05)

    def test_windows_begin_truncate_retried_but_not_other_ioerr(self):
        for code, retry in ((sqlite3.SQLITE_IOERR_TRUNCATE, True),
                            (sqlite3.SQLITE_IOERR_WRITE, False)):
            with self.subTest(code=code):
                failed = FailedBegin(get_connection(self.db), sqlite_error(code))
                def connect(*args, **kwargs):
                    return failed if not failed.closed else get_connection(*args, **kwargs)
                with patch.object(auth_service.sys, "platform", "win32"), \
                        patch.object(auth_service, "get_connection", side_effect=connect) as opens, \
                        patch.object(auth_service.time, "sleep") as pause:
                    if retry:
                        self.change_branch()
                        self.assertEqual(opens.call_count, 2)
                        pause.assert_called_once_with(0.05)
                    else:
                        with self.assertRaises(AuthUnavailable) as raised:
                            self.change_branch()
                        self.assertEqual(opens.call_count, 1)
                        pause.assert_not_called()
                        self.assertIn(f"sqlite_errorcode={code}", raised.exception.__notes__[0])
                        self.assertNotIn("private fixture", str(raised.exception))
                self.assertTrue(failed.closed)

    def test_retry_limit_and_safe_diagnostic(self):
        error = sqlite_error(sqlite3.SQLITE_BUSY)
        with patch.object(auth_service, "get_connection", side_effect=error) as opens, \
                patch.object(auth_service.time, "sleep") as pause:
            with self.assertRaises(AuthUnavailable) as raised:
                self.change_branch()
        self.assertEqual(opens.call_count, len(auth_service._AUTH_ENTRY_RETRY_DELAYS) + 1)
        self.assertEqual([c.args[0] for c in pause.call_args_list],
                         list(auth_service._AUTH_ENTRY_RETRY_DELAYS))
        note = raised.exception.__notes__[0]
        self.assertIn("auth_db_stage=write_entry", note)
        self.assertIn("phase=open", note)
        self.assertIn(f"attempts={opens.call_count}", note)
        self.assertIn("elapsed_ms=", note)
        self.assertNotIn("private fixture", str(raised.exception))
        self.assertEqual(self.query("SELECT name FROM branches"), [("Test",)])

    def test_more_than_three_fast_busy_errors_can_recover(self):
        errors = [sqlite_error(sqlite3.SQLITE_BUSY)] * 5
        with patch.object(auth_service, "get_connection",
                          side_effect=errors + [get_connection(self.db)]) as opens, \
                patch.object(auth_service.time, "sleep") as pause:
            self.change_branch()
        self.assertEqual(opens.call_count, 6)
        self.assertEqual(pause.call_count, 5)
        self.assertEqual(self.query("SELECT name FROM branches"), [("changed",)])

    def test_normal_five_second_busy_wait_can_retry_with_remaining_budget(self):
        calls = []
        clock = [0.0]
        def connect(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                clock[0] += 5.0
                raise sqlite_error(sqlite3.SQLITE_BUSY)
            return get_connection(*args, **kwargs)
        def pause(seconds):
            clock[0] += seconds
        with patch.object(auth_service, "get_connection", side_effect=connect), \
                patch.object(auth_service.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(auth_service.time, "sleep", side_effect=pause):
            with self.auth._db_connection(write=True) as repo:
                self.assertEqual(repo.conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                repo.conn.execute("UPDATE branches SET name='changed'")
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.query("SELECT name FROM branches"), [("changed",)])

    def test_retry_budget_exhausted_does_not_restart(self):
        clock = [0.0]
        def connect(*args, **kwargs):
            clock[0] += 8.0
            raise sqlite_error(sqlite3.SQLITE_BUSY)
        with patch.object(auth_service, "get_connection", side_effect=connect) as opens, \
                patch.object(auth_service.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(auth_service.time, "sleep") as pause:
            with self.assertRaises(AuthUnavailable) as raised:
                self.change_branch()
        opens.assert_called_once()
        pause.assert_not_called()
        self.assertIn("elapsed_ms=8000", raised.exception.__notes__[0])
        self.assertEqual(self.query("SELECT name FROM branches"), [("Test",)])

    def test_real_writer_releases_after_first_busy_timeout(self):
        ready = threading.Event()
        release = threading.Event()
        with closing(get_connection(self.db)) as writer:
            # Hold a real write lock until the retry hook signals the owner.
            writer.execute("BEGIN IMMEDIATE")
            failure = []
            def worker():
                try:
                    with patch.object(auth_service.time, "sleep", side_effect=retry_pause):
                        self.change_branch()
                except BaseException as exc:
                    failure.append(exc)
            def retry_pause(_delay):
                ready.set()
                if not release.wait(5):
                    raise RuntimeError("test writer did not release")
            thread = threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(ready.wait(10), "expected real SQLite contention")
            finally:
                writer.rollback()
                release.set()
                thread.join(15)
            self.assertFalse(thread.is_alive())
            self.assertEqual(failure, [])
        self.assertEqual(self.query("SELECT name FROM branches"), [("changed",)])

    def test_read_failure_is_not_retried(self):
        with patch.object(auth_service, "get_connection",
                          side_effect=sqlite_error(sqlite3.SQLITE_BUSY)) as opens, \
                patch.object(auth_service.time, "sleep") as pause:
            with self.assertRaises(AuthUnavailable):
                with self.auth._db_connection():
                    self.fail("Unexpected read entry")
        opens.assert_called_once()
        pause.assert_not_called()

    def test_operation_error_and_commit_error_never_replayed(self):
        for phase in ("operation", "commit"):
            with self.subTest(phase=phase):
                actual = get_connection(self.db)
                connection = (CommitFailure(actual, sqlite_error(sqlite3.SQLITE_BUSY))
                              if phase == "commit" else actual)
                with patch.object(auth_service, "get_connection", return_value=connection) as opens, \
                        patch.object(auth_service.time, "sleep") as pause:
                    with self.assertRaises(AuthUnavailable) as raised:
                        with self.auth._db_connection(write=True) as repo:
                            repo.conn.execute("UPDATE branches SET name='uncommitted'")
                            if phase == "operation":
                                raise sqlite_error(sqlite3.SQLITE_BUSY)
                opens.assert_called_once()
                pause.assert_not_called()
                self.assertIn(f"auth_db_stage={phase}", raised.exception.__notes__[0])
                self.assertEqual(self.query("SELECT name FROM branches"), [("Test",)])

    def test_account_change_retries_entry_but_preserves_last_admin_and_audit(self):
        owner = self.first()
        access = AdminSessionAccess(self.auth, self.auth.login("owner", PASSWORD))
        access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        failed = FailedBegin(get_connection(self.db), sqlite_error(sqlite3.SQLITE_BUSY))
        def connect(*args, **kwargs):
            if not kwargs["read_only"] and not failed.closed:
                return failed
            return get_connection(*args, **kwargs)
        with patch.object(auth_service, "get_connection", side_effect=connect):
            self.assertTrue(access.set_admin_active(owner.admin_id, is_active=False))
        self.assertTrue(failed.closed)
        self.assertEqual(self.query("SELECT count(*) FROM admin_users WHERE is_active=1"), [(1,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs "
                                    "WHERE target_table='admin_users' AND action='UPDATE'"), [(1,)])
        self.no_session()


class AuthV8EntryTests(unittest.TestCase):
    def test_v8_retry_preserves_role_guards(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Path(temp.name) / "v8.db"
        schema = Path(__file__).resolve().parents[1] / "app/database/schema_v8.sql"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO branches(branch_id,branch_code,name) VALUES('b','BR','Test')")
            conn.commit()
        auth = auth_service.AuthService(db, "BR", require_role_schema=True)
        owner = auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)
        access = AdminSessionAccess(auth, auth.login("owner", PASSWORD))
        manager = access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        other = auth_service.AuthService(db, "BR", require_role_schema=True)
        ordinary = AdminSessionAccess(other, other.login("manager", NEW_PASSWORD))
        with self.assertRaises(AdminPermissionDenied):
            ordinary.set_admin_active(manager.admin_id, is_active=False)
        with self.assertRaises(SuperAdminProtected):
            access.set_admin_active(owner.admin_id, is_active=False)
        failed = FailedBegin(get_connection(db), sqlite_error(sqlite3.SQLITE_BUSY))
        def connect(*args, **kwargs):
            if not kwargs["read_only"] and not failed.closed:
                return failed
            return get_connection(*args, **kwargs)
        with patch.object(auth_service, "get_connection", side_effect=connect):
            self.assertTrue(access.set_admin_active(manager.admin_id, is_active=False))
        self.assertTrue(failed.closed)
        with closing(get_connection(db, read_only=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 8)
            self.assertEqual([tuple(row) for row in conn.execute(
                "SELECT username,is_active FROM admin_users ORDER BY username")],
                [("manager", 0), ("owner", 1)])
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM audit_logs WHERE target_table='admin_users' AND action='UPDATE'"
            ).fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
