"""Real DB lifecycle and bounded process-local authentication write gate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading
import unittest
from unittest.mock import patch

from app.database.auth_write_gate import auth_write_gate
from app.database.connection import get_connection
from app.models.auth import AuthUnavailable, SessionRequired
from app.services import auth_service, auth_audit
from test_admin_login import DbCase, PASSWORD, make_db
from test_admin_roles_v2 import create_db


class DelayedClose:
    """Hold the actual handle open after commit to exercise the close boundary."""
    def __init__(self, conn, entered, release, finished):
        self.conn, self.entered, self.release, self.finished = conn, entered, release, finished

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def close(self):
        self.entered.set()
        try:
            if not self.release.wait(5):
                raise RuntimeError("fixture failed to release close")
        finally:
            self.conn.close()
            self.finished.set()


class AuthWriteGateTests(DbCase):
    def change(self, service, name):
        with service._db_connection(write=True) as repo:
            repo.conn.execute("UPDATE branches SET name=? WHERE branch_id='b'", (name,))

    def test_second_service_cannot_open_until_first_handle_closes(self):
        second = self.service()
        closing_now, release_close, closed = (threading.Event() for _ in range(3))
        second_at_gate, second_opened = threading.Event(), threading.Event()
        local = threading.local()
        def connect(*args, **kwargs):
            if local.first:
                return DelayedClose(get_connection(*args, **kwargs),
                                    closing_now, release_close, closed)
            second_opened.set()
            if not closed.is_set():
                raise AssertionError("second writer opened before the first closed")
            return get_connection(*args, **kwargs)

        @contextmanager
        def observed_gate(*args, **kwargs):
            if not local.first:
                second_at_gate.set()
            with auth_write_gate(*args, **kwargs):
                yield

        def worker(service, first, name):
            local.first = first
            self.change(service, name)

        with patch.object(auth_service, "get_connection", side_effect=connect), \
                patch.object(auth_service, "auth_write_gate", side_effect=observed_gate), \
                ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(worker, self.auth, True, "first")
            try:
                self.assertTrue(closing_now.wait(5))
                other = pool.submit(worker, second, False, "second")
                self.assertTrue(second_at_gate.wait(5))
                self.assertFalse(second_opened.wait(0.25))
            finally:
                release_close.set()
            first.result(timeout=10)
            other.result(timeout=10)
        self.assertTrue(closed.is_set())
        self.assertEqual(self.query("SELECT name FROM branches"), [("second",)])

    def test_gate_timeout_is_distinct_from_sqlite_error_and_does_not_open(self):
        second = self.service()
        with auth_write_gate(self.db, timeout=1), \
                patch.object(auth_service, "_AUTH_ENTRY_RETRY_WINDOW", 0.1), \
                patch.object(auth_service, "get_connection", wraps=get_connection) as opens, \
                ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.change, second, "unexpected")
            with self.assertRaises(AuthUnavailable) as raised:
                future.result(timeout=5)
            note = raised.exception.__notes__[0]
            self.assertIn("auth_db_stage=write_gate; reason=timeout", note)
            self.assertNotIn("sqlite_errorcode", note)
            opens.assert_not_called()
        self.change(second, "recovered")
        self.assertEqual(self.query("SELECT name FROM branches"), [("recovered",)])

    def test_alias_path_nested_write_fails_without_self_deadlock(self):
        alias = self.db.parent / ".." / self.db.parent.name / self.db.name
        second = auth_service.AuthService(str(alias), "BR")
        with self.auth._db_connection(write=True) as repo:
            with self.assertRaises(AuthUnavailable) as raised:
                self.change(second, "unexpected")
            self.assertIn("reason=nested_writer", raised.exception.__notes__[0])
            repo.conn.execute("UPDATE branches SET name='outer'")
        self.change(second, "recovered")
        self.assertEqual(self.query("SELECT name FROM branches"), [("recovered",)])

    def test_reads_and_other_databases_do_not_wait_on_gate(self):
        db2 = self.db.with_name("other.db")
        make_db(db2)
        second = auth_service.AuthService(db2, "BR")
        with auth_write_gate(self.db, timeout=1), ThreadPoolExecutor(max_workers=2) as pool:
            def read():
                with self.auth._db_connection() as repo:
                    return repo.conn.execute("SELECT name FROM branches").fetchone()[0]
            reader = pool.submit(read)
            writer = pool.submit(self.change, second, "other")
            self.assertEqual(reader.result(timeout=5), "Test")
            writer.result(timeout=5)
        self.assertEqual(self.query("SELECT name FROM branches"), [("Test",)])

    def test_rollback_releases_gate_and_preserves_data(self):
        with self.assertRaisesRegex(FixtureError, "fixture"):
            # Use a custom exception not mapped by AuthService to exercise
            # the contextmanager's finally via the real rollback path.
            with self.auth._db_connection(write=True) as repo:
                repo.conn.execute("UPDATE branches SET name='uncommitted'")
                raise FixtureError("fixture")
        self.assertEqual(self.query("SELECT name FROM branches"), [("Test",)])
        self.change(self.service(), "recovered")
        self.assertEqual(self.query("SELECT name FROM branches"), [("recovered",)])


class FixtureError(Exception):
    pass


class AuthAuditWriteGateTests(DbCase):
    def test_terminal_audit_respects_gate_and_does_not_revive_logout(self):
        db = self.db.with_name("roles.db")
        create_db(db, 2)
        auth = auth_service.AuthService(db, "BR", require_role_schema=True)
        auth.register_first_admin("owner", "Owner", PASSWORD, PASSWORD)
        session = auth.login("owner", PASSWORD)
        with auth_write_gate(db, timeout=1), \
                patch.object(auth_audit, "get_connection", wraps=get_connection) as opens, \
                ThreadPoolExecutor(max_workers=1) as pool, \
                self.assertLogs(auth_audit.logger, level="WARNING"):
            self.assertTrue(pool.submit(auth.logout, expected_session=session).result(timeout=5))
            opens.assert_not_called()
        self.assertTrue(auth.last_logout_audit_failed)
        with self.assertRaises(SessionRequired):
            auth.require_session(expected_session=session)
        # Subsequent login and logout must not be blocked by leaked gate state.
        session = auth.login("owner", PASSWORD)
        self.assertTrue(auth.logout(expected_session=session))
        self.assertFalse(auth.last_logout_audit_failed)


if __name__ == "__main__":
    unittest.main()
