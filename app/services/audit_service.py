"""Common transaction-scoped audit API for trusted application services.

Not an authentication mechanism. Caller must supply an authenticated admin ID
or a trusted SYSTEM context, and must not commit/rollback inside track().
"""
from contextlib import contextmanager
from uuid import uuid4

from app.models.audit import AuditActor
from app.repositories.audit_repository import AuditRepository

ACTIONS = {"CREATE", "UPDATE", "ASSIGN", "RETURN", "VOID", "CONFIRM",
           "REVIEW", "FINALIZE", "ADJUST", "CLOCK_HOLD_RELEASE"}


class AuditService:
    def __init__(self, conn, branch_id: str, actor: AuditActor):
        self.conn = conn
        self.branch_id = branch_id
        self.actor = actor
        self.repo = AuditRepository(conn)

    def _validate_actor(self):
        if not self.repo.branch_exists(self.branch_id):
            raise ValueError("Unknown branch")
        if self.actor.actor_type == "ADMIN":
            if not self.actor.admin_id or not self.repo.active_admin(self.actor.admin_id):
                raise ValueError("Unknown or inactive administrator")
        elif self.actor.actor_type != "SYSTEM" or self.actor.admin_id is not None:
            raise ValueError("Invalid audit actor")

    @contextmanager
    def transaction(self):
        """Own a complete write transaction; multiple track() calls may join it."""
        if self.conn.in_transaction:
            raise RuntimeError("AuditService.transaction requires its own transaction")
        if self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Audit writes require foreign_keys=ON")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._validate_actor()
            yield self
            if not self.conn.in_transaction:
                raise RuntimeError("Transaction ended unexpectedly")
            self.conn.commit()
        except BaseException:
            if self.conn.in_transaction:
                self.conn.rollback()
            raise

    @contextmanager
    def track(self, table: str, target_id: str, action: str, reason: str):
        """Snapshot before/after and insert audit row inside the same savepoint.

        The caller owns the outer transaction. One target per track; for a
        multi-row mutation use one track per row inside a single transaction.
        The block must not commit or rollback, or modify untracked targets.
        """
        if not self.conn.in_transaction:
            raise RuntimeError("Audit tracking requires an active transaction")
        if self.conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Audit writes require foreign_keys=ON")
        if action not in ACTIONS:
            raise ValueError("Unsupported audit action")
        if not isinstance(reason,str) or not reason.strip() or len(reason.strip()) > 500:
            raise ValueError("A reason of 1..500 characters is required")
        if not isinstance(target_id,str) or not target_id.strip():
            raise ValueError("Target ID is required")
        reason = reason.strip()
        if action == "CLOCK_HOLD_RELEASE":
            if table != "app_settings" or not target_id.startswith("clock_hold:"):
                raise ValueError("Invalid clock hold release target")
        elif table == "app_settings" and target_id.startswith("clock_hold:"):
            raise ValueError("Clock hold is managed by clock recovery workflow")
        self._validate_actor()
        # A savepoint prevents a successful business write from escaping if
        # the audit insert fails and the caller catches the exception.
        savepoint = "audit_" + uuid4().hex
        self.conn.execute(f"SAVEPOINT {savepoint}")
        try:
            before = self.repo.snapshot(self.branch_id,table,target_id)
            if action in {"CREATE","ASSIGN"} and before is not None:
                raise ValueError("Create/assign requires a new target")
            if action not in {"CREATE","ASSIGN"} and not (action=="REVIEW" and table=="attendance_event_reviews") and before is None:
                raise ValueError("Existing audit target required")
            if action=="REVIEW" and table=="attendance_event_reviews" and before is not None:
                raise ValueError("Review records are append-only")
            yield
            if not self.conn.in_transaction:
                raise RuntimeError("Transaction ended inside audit tracking")
            after = self.repo.snapshot(self.branch_id,table,target_id)
            if action == "CLOCK_HOLD_RELEASE":
                if after is not None:
                    raise ValueError("Clock hold must be removed by release")
                old, new = before.public, {"hold":None,"quality":"LOCAL"}
            else:
                if after is None:
                    raise ValueError("Physical deletion is not an audited operation")
                if before == after:
                    raise ValueError("No auditable change detected")
                old = None if before is None else dict(before.public)
                new = dict(after.public)
                if before is not None:
                    changed = {k for k in before.public if before.public[k] != after.public[k]}
                    changed |= {k for k in before.private if before.private[k] != after.private[k]}
                    old["_changed_fields"] = sorted(changed)
                    new["_changed_fields"] = sorted(changed)
            self.repo.append(branch_id=self.branch_id,actor=self.actor,action=action,
                             table=table,target_id=target_id,before=old,after=new,reason=reason)
            self.conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                self.conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            raise

    def list_logs(self, **filters):
        """Read-only, branch-scoped lookup. Caller authorization still required."""
        self._validate_actor()
        return self.repo.list(self.branch_id, **filters)
