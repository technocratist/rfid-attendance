"""An admin screen/service access context bound to one issued login.

It is not a transferable token. The AuthService checks object identity and the
current DB on every use, including before write transactions in managed APIs.
"""
from dataclasses import dataclass
from app.models.auth import AdminSession, SessionRequired


@dataclass(frozen=True)
class AdminSessionAccess:
    auth: object
    session: AdminSession

    def __post_init__(self):
        if not isinstance(self.session, AdminSession):
            raise SessionRequired("관리자 로그인이 필요합니다.")

    def require_session(self):
        return self.auth.require_session(expected_session=self.session)

    def authorized_connection(self, *, write=False):
        """Internal Service transaction bound to this specific login and DB."""
        return self.auth.authorized_connection(expected_session=self.session, write=write)

    def require_manager(self):
        return self.auth.require_manager(expected_session=self.session)

    def delete_admin_account(self, target_admin_id):
        return self.auth.delete_admin_account(target_admin_id, expected_session=self.session)

    def record_activity(self):
        return self.auth.record_activity(expected_session=self.session)

    def idle_remaining_ms(self):
        return self.auth.idle_remaining_ms(expected_session=self.session)

    def register_additional_admin(self, username, display_name, password, confirmation):
        return self.auth.register_additional_admin(
            username, display_name, password, confirmation, expected_session=self.session)

    def list_admin_accounts(self):
        return self.auth.list_admin_accounts(expected_session=self.session)

    def set_admin_active(self, target_admin_id, *, is_active):
        return self.auth.set_admin_active(
            target_admin_id, is_active=is_active, expected_session=self.session)

    def change_password(self, current, new, *confirmation):
        # Preserve the existing trusted two-argument Python API. The
        # interactive controller always passes a third confirmation value.
        return self.auth.change_password(
            current, new, *confirmation, expected_session=self.session)
