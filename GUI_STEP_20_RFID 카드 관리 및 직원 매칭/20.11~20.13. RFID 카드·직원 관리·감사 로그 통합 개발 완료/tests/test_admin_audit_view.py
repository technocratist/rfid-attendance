"""STEP 18.10.1: query, safe projection, permissions, real Tk lifecycle."""
from contextlib import closing
from datetime import date, datetime
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.database.connection import get_connection
from app.infrastructure.system_clock import KST
from app.models.audit import AuditActor
from app.models.auth import AdminPermissionDenied, InvalidPassword, SessionRequired, SessionExpired
from app.repositories.audit_repository import AuditRepository
from app.services.admin_audit_query import (
    AdminAuditQueryService, AuditQuery, AuditQueryError, AuditQueryUnavailable, PAGE_SIZE,
)
from test_admin_roles_v2 import Base
from test_admin_login import PASSWORD, NEW_PASSWORD, WRONG, tk


class AuditViewFixture(Base):
    def setUp(self):
        super().setUp()
        self.owner = self.first()
        self.access = self.bind()
        self.manager = self.second(self.access)
        self.viewer = AdminAuditQueryService(self.access)

    def add_event(self, action="LOGIN_FAILED", *, target=None, actor=None, branch="b",
                  table="admin_auth", before=None, after=None, reason=None, at=None):
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            audit_id = AuditRepository(conn).append(
                branch_id=branch, actor=AuditActor.admin(actor) if actor else AuditActor.system(),
                action=action, table=table, target_id=target or self.manager.admin_id,
                before=before, after=after, reason=reason or action)
            # Explicit timestamp fixture requires direct INSERT, not updating
            # an append-only record. When at is provided use a separate helper.
            if at is not None:
                conn.rollback()
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""INSERT INTO audit_logs(audit_id,branch_id,admin_id,actor_type,
                    action,target_table,target_id,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (audit_id, branch, actor, "ADMIN" if actor else "SYSTEM", action,
                     table, target or self.manager.admin_id, reason or action, at))
            conn.commit()
            return audit_id

    def load(self, **kwargs):
        return self.viewer.load(AuditQuery(**kwargs))

    def rows(self, **kwargs):
        return self.load(**kwargs).rows

    def snapshot(self):
        return self.query("SELECT * FROM audit_logs ORDER BY rowid")


class AuditQueryTests(AuditViewFixture):
    def test_actual_auth_and_account_events_are_read_only(self):
        other = self.service()
        with self.assertRaises(InvalidPassword):
            other.login("manager", WRONG)
        other.login("manager", NEW_PASSWORD)
        other.logout()
        self.access.set_admin_active(self.manager.admin_id, is_active=False)
        before = self.snapshot()
        auth = self.rows(category="admin_auth")
        self.assertEqual({r.event for r in auth}, {"로그인 성공", "로그인 실패", "로그아웃"})
        fail = self.rows(action="LOGIN_FAILED")[0]
        self.assertEqual(fail.actor, "SYSTEM (시스템)")
        self.assertIn("manager", fail.target)
        self.assertEqual(fail.status, "failure")
        changes = self.rows(category="admin_users", action="UPDATE")
        self.assertEqual(len(changes), 1)
        self.assertIn("관리자 계정 비활성화", changes[0].reason)
        self.assertIn("변경 전: 활성 상태: 활성", changes[0].detail)
        self.assertIn("변경 후: 활성 상태: 비활성", changes[0].detail)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.query("PRAGMA user_version"), [(2,)])

    def test_search_actor_or_target_and_deleted_identity(self):
        self.add_event(target=self.manager.admin_id)
        self.access.delete_admin_account(self.manager.admin_id)
        by_user = self.rows(search="MANAGER")
        self.assertTrue(by_user)
        self.assertEqual(by_user, self.rows(search="Manager"))
        self.assertTrue(all("manager" in r.target or "manager" in r.actor for r in by_user))
        self.assertTrue(any("[삭제됨]" in r.target for r in by_user))
        self.assertTrue(any(r.event == "계정 변경" and "owner" in r.actor
                            for r in self.rows(search="owner")))
        # Literal matching and bound parameters, not LIKE interpolation.
        for value in ("%", "_", "' OR 1=1 --", "missing user"):
            self.assertEqual(self.rows(search=value), ())

    def test_korean_name_search(self):
        account = self.access.register_additional_admin("korean", "홍길동", NEW_PASSWORD, NEW_PASSWORD)
        self.add_event(target=account.admin_id)
        self.assertEqual(len(self.rows(search="길동", action="LOGIN_FAILED")), 1)

    def test_unknown_target_not_imputed_to_actor(self):
        self.add_event(target="UNKNOWN_ACCOUNT")
        row = self.rows(action="LOGIN_FAILED")[0]
        self.assertEqual(row.target, "알 수 없는 계정")
        self.assertEqual(row.actor, "SYSTEM (시스템)")
        self.assertEqual(self.rows(action="LOGIN_FAILED", search="owner"), ())

    @patch("app.services.admin_audit_query.today_kst", return_value=date(2026, 12, 29))
    def test_kst_inclusive_range_and_combined_filters(self, _today):
        start = int(datetime(2026, 12, 28, tzinfo=KST).timestamp())
        end = int(datetime(2026, 12, 29, tzinfo=KST).timestamp())
        for at in (start-1, start, end-1, end):
            self.add_event(at=at)
        rows = self.rows(category="admin_auth", action="LOGIN_FAILED",
                         search="manager", start="2026-12-28", end="2026-12-28")
        self.assertEqual([r.timestamp for r in rows], ["2026-12-28 23:59:59", "2026-12-28 00:00:00"])
        self.assertEqual(len(self.rows(action="LOGIN_FAILED", start="2026-12-29")), 1)
        self.assertEqual(len(self.rows(action="LOGIN_FAILED", end="2026-12-27")), 1)

    def test_invalid_filters(self):
        for kwargs in (
            {"start":"2026-02-30"}, {"end":"20261229"}, {"start":"2027-01-01","end":"2026-01-01"},
            {"category":"attendance_events"}, {"action":"BAD"}, {"search":"a"*101}, {"page":-1},
            {"page":True}, {"end":"9999-12-31"}, {"start":"hello"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(AuditQueryError):
                self.load(**kwargs)

    @patch("app.services.admin_audit_query.today_kst", return_value=date(2026, 12, 29))
    def test_future_date_blocked_before_audit_db_read(self, _today):
        with patch("app.services.admin_audit_query.get_connection") as opener:
            with self.assertRaises(AuditQueryError):
                self.load(end="2027-01-01")
            opener.assert_not_called()

    def test_branch_and_category_isolation(self):
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        foreign = self.add_event(branch="other")
        unrelated = self.add_event(table="attendance_events")
        visible = self.add_event()
        ids = {r.audit_id for r in self.rows()}
        self.assertIn(visible, ids)
        self.assertNotIn(foreign, ids)
        self.assertNotIn(unrelated, ids)

    def test_pagination_total_order_for_equal_timestamps(self):
        epoch = 1800000000
        ids = {self.add_event(at=epoch) for _ in range(PAGE_SIZE+3)}
        first = self.load(action="LOGIN_FAILED")
        second = self.load(action="LOGIN_FAILED", page=1)
        self.assertEqual(len(first.rows), PAGE_SIZE)
        self.assertTrue(first.has_next)
        self.assertEqual(len(second.rows), 3)
        self.assertFalse(second.has_next)
        self.assertEqual([r.audit_id for r in first.rows+second.rows], sorted(ids, reverse=True))
        self.assertEqual(self.load(action="LOGIN_FAILED", page=2).rows, ())

    def test_lock_expiry_logout_colors_and_safe_details(self):
        for action, status in (
            ("LOGIN_LOCKED","warning"), ("LOGIN_BLOCKED","warning"),
            ("SESSION_EXPIRED","ended"), ("SESSION_REVOKED","warning"),
            ("PASSWORD_VERIFY_FAILED","failure"), ("PASSWORD_VERIFY_BLOCKED","warning"),
        ):
            self.add_event(action, after={"source":"PASSWORD_CHANGE","failures":5,"locked_until":1800000000})
            row, = self.rows(action=action)
            self.assertEqual(row.status,status)
            self.assertIn("실패 횟수: 5",row.detail)
            self.assertIn("잠금 해제 예정",row.detail)

    def test_raw_secret_json_and_reason_never_returned(self):
        secret = "secret-never-render-123"
        evil = {"source":secret, "failures":secret, "locked_until":secret,
                "session_id":secret, "password_hash":secret, "unknown":secret,
                "role":secret, "deleted_by":secret, "username":secret,
                "_changed_fields":["password_hash",secret,{"bad":secret}]}
        self.add_event(after=evil, reason=secret)
        self.add_event("UPDATE", table="admin_users", before=evil, after=evil, reason=secret)
        result = self.rows()
        self.assertNotIn(secret,repr(result))
        self.assertIn("비밀번호 (값 비공개)", repr(result))
        self.assertIn("원문 비공개", repr(result))
        self.assertNotIn(PASSWORD,repr(result))
        self.assertNotIn(NEW_PASSWORD,repr(result))

    def test_invalid_json_shape_and_out_of_range_time_safe(self):
        self.add_event(after=["secret", {"password_hash":"secret"}])
        self.add_event(at=2**62)
        self.assertTrue(any(r.timestamp == "시각 확인 필요" for r in self.rows(action="LOGIN_FAILED")))
        self.assertNotIn("secret", repr(self.rows(action="LOGIN_FAILED")))

    def test_general_admin_denied_before_query_or_detail(self):
        ordinary = self.bind(self.service(), "manager", NEW_PASSWORD)
        denied = AdminAuditQueryService(ordinary)
        with patch("app.services.admin_audit_query.get_connection") as connect:
            with self.assertRaises(AdminPermissionDenied):
                denied.load(AuditQuery())
            with self.assertRaises(AdminPermissionDenied):
                denied.require_access()
            connect.assert_not_called()
        self.assertIs(ordinary.require_session(), ordinary.session)

    def test_old_access_and_unauthenticated_rejected(self):
        self.auth.logout()
        self.bind()
        with patch("app.services.admin_audit_query.get_connection") as connect:
            with self.assertRaises(SessionRequired):
                self.viewer.load(AuditQuery())
            connect.assert_not_called()
        with self.assertRaises(SessionRequired):
            AdminAuditQueryService(None)

    def test_expiry_during_query_never_returns_rows(self):
        original = AuditRepository.list
        def lapse(repo, *args, **kwargs):
            rows = original(repo, *args, **kwargs)
            self.elapsed += 11
            return rows
        with patch.object(AuditRepository, "list", lapse):
            with self.assertRaises(SessionExpired):
                self.viewer.load(AuditQuery())

    def test_read_failure_sanitized_and_connection_is_read_only(self):
        with patch("app.services.admin_audit_query.get_connection", wraps=get_connection) as opener:
            self.rows()
            opener.assert_called_once_with(self.db, read_only=True)
        with patch("app.services.admin_audit_query.get_connection", side_effect=sqlite3.OperationalError("secret")):
            with self.assertRaises(AuditQueryUnavailable) as cm:
                self.load()
            self.assertNotIn("secret",str(cm.exception))


class LegacyAuditPermissionTests(Base):
    VERSION = 1
    def test_legacy_role_cannot_read_v2_audit_view(self):
        self.first()
        access = self.bind()
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(access).load(AuditQuery())


@unittest.skipIf(tk is None, "Tkinter unavailable")
class AuditRealGuiTests(AuditViewFixture):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.addCleanup(self._close)
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        self.controller = AuthController(self.root, self.auth, initial="audit",
            context=AdminContext(AdminSettings(self.db, "BR"), self.auth))

    def _close(self):
        try:
            self.controller.close()
        except tk.TclError:
            pass

    def login(self, username="owner", password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username,password))
        self.root.update()
        return self.controller.app

    def test_widget_filters_details_colors_and_hide_clears_data(self):
        app = self.login()
        self.assertEqual(app.active_key,"audit")
        event_id = self.add_event()
        page = app.pages["audit"]
        page.action.set("로그인 실패")
        page.search.set("manager")
        page.search_button.invoke()
        self.root.update()
        self.assertEqual(page.table.tree.get_children(), (event_id,))
        self.assertEqual(page.table.tree.item(event_id,"tags"), ("failure",))
        page.table.tree.selection_set(event_id)
        self.root.update()
        self.assertIn("SYSTEM",page.detail_text.get("1.0","end"))
        self.assertIn("manager",page.detail_text.get("1.0","end"))
        page.start.set("bad")
        page.search_button.invoke()
        self.assertEqual(page.table.tree.get_children(), ())
        self.assertNotIn("manager",page.detail_text.get("1.0","end"))
        page.reset_button.invoke()
        self.assertTrue(page.table.tree.get_children())
        app.show_page("home")
        self.root.update()
        self.assertEqual(page.table.tree.get_children(), ())
        self.assertFalse(page._rows)
        self.assertTrue(app.show_page("audit"))
        self.assertTrue(page.table.tree.get_children())

    def test_calendar_filters_range_and_page_hide_closes_popup(self):
        app = self.login()
        page = app.pages["audit"]
        today = date(2026, 12, 29)
        for picker in (page.start_entry, page.end_entry):
            picker.today = lambda: today
            picker.max_date = lambda: today
        at = int(datetime(2026, 12, 28, 12, tzinfo=KST).timestamp())
        event_id = self.add_event(at=at)
        self.add_event(at=at - 86400)
        page.action.set("로그인 실패")
        chosen = date(2026, 12, 28)
        page.start_entry.open().day_buttons[chosen].invoke()
        page.end_entry.open().day_buttons[chosen].invoke()
        with patch("app.services.admin_audit_query.today_kst", return_value=today):
            page.search_button.invoke()
        self.assertEqual(page.table.tree.get_children(), (event_id,))
        self.assertEqual(page.start.get(), chosen.isoformat())
        self.assertEqual(page.end.get(), chosen.isoformat())
        open_popup = page.end_entry.open()
        self.assertTrue(app.show_page("home"))
        self.root.update()
        self.assertFalse(open_popup.winfo_exists())
        self.assertIsNone(self.root.grab_current())
        self.assertIsNone(page.end_entry.popup)
        self.assertTrue(app.show_page("audit"))
        page.reset_button.invoke()
        self.assertEqual((page.start.get(), page.end.get()), ("", ""))

    def test_calendar_closes_on_expired_session(self):
        app = self.login()
        page = app.pages["audit"]
        popup = page.start_entry.open()
        self.assertIsNotNone(popup)
        self.elapsed += 11
        self.controller._check_session(self.controller._session_access)
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(popup.winfo_exists())
        self.assertIsNone(self.root.grab_current())

    def test_ordinary_route_hidden_direct_access_blocked_without_logout(self):
        app = self.login("manager", NEW_PASSWORD)
        self.assertEqual(app.active_key,"home")
        self.assertNotIn("audit",app.nav_buttons)
        self.assertNotIn("audit",app.pages["home"].shortcuts)
        self.assertFalse(app.show_page("audit"))
        self.assertEqual(app.active_key,"home")
        with self.assertRaises(AdminPermissionDenied):
            app.refresh_audit(AuditQuery())
        self.assertIsNotNone(self.controller.app)

    def test_expiry_clears_display_and_old_callbacks(self):
        app = self.login()
        page = app.pages["audit"]
        self.assertTrue(page.table.tree.get_children())
        self.elapsed += 11
        page.refresh()
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(page._rows)
        self.assertFalse(page.winfo_exists())
        self.login("manager", NEW_PASSWORD)
        self.assertNotIn("audit",self.controller.app.nav_buttons)


if __name__ == "__main__":
    unittest.main()
