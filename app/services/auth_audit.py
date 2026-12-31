"""STEP 18.10 authentication-event audit, separate from account mutations.

Events use the existing append-only audit_logs table. Never persist supplied
usernames, passwords, hashes, raw errors, or a reusable session credential.
Only v2 authentication uses these events; the legacy v1 API is unchanged.
"""
from contextlib import closing
import logging

from app.database.connection import get_connection
from app.database.auth_write_gate import auth_write_gate
from app.database.schema_versions import schema_version, ROLE_SCHEMA_VERSIONS
from app.models.audit import AuditActor
from app.repositories.audit_repository import AuditRepository

logger = logging.getLogger(__name__)
AUTH_TARGET = "admin_auth"
UNKNOWN_TARGET = "UNKNOWN_ACCOUNT"
ATTEMPT_ACTIONS = frozenset({"LOGIN_FAILED", "LOGIN_LOCKED", "LOGIN_BLOCKED",
                             "PASSWORD_VERIFY_FAILED", "PASSWORD_VERIFY_BLOCKED"})
END_REASONS = {
    "MANUAL": "LOGOUT",
    "APP_CLOSED": "LOGOUT",
    "RELOGIN": "LOGOUT",
    "PASSWORD_CHANGED": "LOGOUT",
    "IDLE_TIMEOUT": "SESSION_EXPIRED",
    "ACCOUNT_CHANGED": "SESSION_REVOKED",
    "AUTH_ERROR": "SESSION_REVOKED",
}


def account_target(conn, username):
    """Resolve only a persisted ID, including deleted accounts; never copy input."""
    if username is None:
        return None
    row = conn.execute(
        "SELECT admin_id FROM admin_users WHERE username=? COLLATE NOCASE",
        (username,)).fetchone()
    return None if row is None else row["admin_id"]


def record_attempt(conn, branch_id, action, admin_id, state, *, source="LOGIN"):
    if action not in ATTEMPT_ACTIONS or source not in ("LOGIN", "PASSWORD_CHANGE"):
        raise ValueError("Invalid authentication audit event")
    # The attempt was NOT authenticated. Even for a known target, the actor
    # is SYSTEM rather than impersonating the administrator.
    return AuditRepository(conn).append(
        branch_id=branch_id, actor=AuditActor.system(), action=action,
        table=AUTH_TARGET, target_id=admin_id or UNKNOWN_TARGET,
        before=None, after={"source": source, "failures": state.failures,
                           "locked_until": state.locked_until},
        reason=action)


def record_login(conn, session):
    return AuditRepository(conn).append(
        branch_id=session.branch_id, actor=AuditActor.admin(session.admin_id),
        action="LOGIN_SUCCESS", table=AUTH_TARGET, target_id=session.admin_id,
        before=None, after={"session_id": session.audit_session_id},
        reason="LOGIN_SUCCESS")


def record_session_end(db_path, session, reason):
    """Best-effort terminal event AFTER clearing memory and closing outer DB work.

    A log write failure must never revive a session, prevent logout, or mask
    the original authorization error. No retry of uncertain commits.
    """
    action = END_REASONS[reason]
    try:
        # Join the managed writer gate; the caller has already released its
        # transaction. Bound this best-effort wait separately from DB waiting.
        with auth_write_gate(db_path, timeout=1.0), \
                closing(get_connection(db_path, read_only=False)) as conn:
            # Bound additional DB lock wait during logout. The shared opener
            # may still perform its existing Windows connection retry.
            conn.execute("PRAGMA busy_timeout = 1000")
            conn.execute("BEGIN IMMEDIATE")
            if schema_version(conn) not in ROLE_SCHEMA_VERSIONS:
                raise RuntimeError("Authentication audit requires role schema")
            repo = AuditRepository(conn)
            # Only an explicit/manual or normal close of an active account
            # is attributed to ADMIN. Forced termination is SYSTEM.
            actor = AuditActor.system()
            if reason in ("MANUAL", "APP_CLOSED", "RELOGIN") and repo.active_admin(session.admin_id):
                actor = AuditActor.admin(session.admin_id)
            repo.append(branch_id=session.branch_id, actor=actor,
                        action=action, table=AUTH_TARGET, target_id=session.admin_id,
                        before=None, after={"session_id": session.audit_session_id},
                        reason=reason)
            conn.commit()
    except Exception:
        logger.warning("AUTH_AUDIT_WRITE_FAILED action=%s", action)
        return False
    return True
