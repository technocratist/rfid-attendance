"""Audit actor context and immutable query results."""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class AuditActor:
    actor_type: Literal["ADMIN", "SYSTEM"]
    admin_id: str | None = None

    @classmethod
    def admin(cls, admin_id: str):
        """ID must come from a trusted, authenticated administrator context."""
        return cls("ADMIN", admin_id)

    @classmethod
    def system(cls):
        return cls("SYSTEM")


@dataclass(frozen=True)
class AuditLog:
    audit_id: str
    branch_id: str
    admin_id: str | None
    actor_type: str
    action: str
    target_table: str
    target_id: str
    before_json: str | None
    after_json: str | None
    reason: str
    created_at: int
