"""Process-local serialization for managed administrator SQLite writers.

This does not replace SQLite locking, transaction validation, constraints or
cross-process conflict handling. Hold it from BEFORE opening a connection
through commit/rollback AND close. Never hold the registry condition during SQL.
"""
from contextlib import contextmanager
import os
from pathlib import Path
from threading import Condition, get_ident
from time import monotonic


class AuthWriteGateError(RuntimeError):
    def __init__(self, reason, elapsed_ms):
        super().__init__("Administrator write gate unavailable")
        self.reason = reason
        self.elapsed_ms = elapsed_ms


_condition = Condition()
_owners = {}  # Active paths only; no unbounded registry of completed temp DBs.


@contextmanager
def auth_write_gate(db_path, *, timeout):
    """Wait at most timeout seconds for a writer in this process.

    Same resolved path (including case normalization on Windows) shares a gate
    across AuthService instances. Different databases and readers are independent.
    A same-thread nested writer is forbidden rather than deadlocking itself.
    """
    key = os.path.normcase(str(Path(db_path).expanduser().resolve()))
    owner = get_ident()
    started = monotonic()
    deadline = started + timeout
    with _condition:
        while key in _owners:
            if _owners[key] == owner:
                raise AuthWriteGateError("nested_writer", int((monotonic() - started) * 1000))
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise AuthWriteGateError("timeout", int((monotonic() - started) * 1000))
            _condition.wait(remaining)
        _owners[key] = owner
    try:
        yield
    finally:
        with _condition:
            del _owners[key]
            _condition.notify_all()
