"""STEP 19.4–19.7, temporary v3 DB; real Tk tests skip without display."""
from dataclasses import replace
import unittest
from unittest.mock import patch, Mock

from app.models.auth import AdminPermissionDenied
from app.models.employee import EmployeeValidationError, EmployeeStateError
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.employee_service import EmployeeService
from app.services.admin_session_access import AdminSessionAccess
from test_admin_employee_management import Fixture, DATA, NOW
from test_admin_login import PASSWORD, NEW_PASSWORD, tk


class EmployeeAuditTests(Fixture):
    VERSION = 3

    def setUp(self):
        super().setUp()
        self.owner, self.access = self.setup_admin()
        self.service = EmployeeService(self.access)
        self.viewer = AdminAuditQueryService(self.access)

    def audit(self, **kwargs):
        return self.viewer.load(AuditQuery(category="employees", **kwargs)).rows

    def test_current_branch_and_general_admin_scope(self):
        self.assertEqual(self.service.branch_info(), ("BR", "Test"))
        manager = self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        auth = self.auth()
        ordinary = AdminSessionAccess(auth, auth.login("manager", NEW_PASSWORD))
        svc = EmployeeService(ordinary)
        e = svc.register(DATA)
        self.assertEqual(e.branch_code, "BR")
        self.assertEqual(svc.branch_info(), ("BR", "Test"))
        self.assertIn("manager", self.audit(action="CREATE", search="manager")[0].actor)
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(ordinary).load(AuditQuery(category="employees"))
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        other_auth = self.auth("OTHER")
        other = EmployeeService(AdminSessionAccess(other_auth, other_auth.login("owner", PASSWORD)))
        self.assertEqual(other.branch_info(), ("OTHER", "Other"))
        self.assertEqual(other.search().total, 0)
        other.register(DATA)
        self.assertEqual(len(self.audit()), 1)
        # Administrators are global accounts, but employee/audit queries use
        # only the currently authenticated branch.
        self.assertEqual(self.query("SELECT DISTINCT branch_id FROM employees ORDER BY branch_id"),
                         [("b",), ("other",)])

    def test_create_edit_status_and_safe_audit_projection(self):
        e = self.service.register(DATA)
        e = self.service.update(e.employee_id, replace(e.as_input(), name="Private Other",
                                employee_code="PRIVATECODE", phone="01098765432", position="계약직"),
                                expected_revision=e.revision)
        e = self.service.update(e.employee_id, replace(e.as_input(), status="INACTIVE"),
                                expected_revision=e.revision)
        e = self.service.update(e.employee_id, replace(e.as_input(), status="RESIGNED", resigned_on="2026-12-29"),
                                expected_revision=e.revision)
        rows = self.audit()
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(self.audit(action="CREATE")), 1)
        self.assertEqual(len(self.audit(action="UPDATE")), 3)
        self.assertEqual(len(self.audit(search="owner")), 4)
        self.assertEqual(self.audit(search="PRIVATECODE"), ())
        self.assertEqual(self.audit(action="LOGIN_FAILED"), ())
        self.assertTrue(any(r.event == "직원 등록" for r in rows))
        self.assertTrue(any("재직 상태: 퇴직" in r.detail for r in rows))
        self.assertEqual(sum(r.reason == "직원 재직 상태 변경" for r in rows), 2)
        self.assertTrue(all(r.target.startswith("직원 ") for r in rows))
        self.assertTrue(any("전화번호 (값 비공개)" in r.detail for r in rows))
        stored = self.query("SELECT before_json,after_json,reason FROM audit_logs WHERE target_table='employees'")
        for secret in (DATA.name, DATA.phone, "01012340000", "Private Other",
                       "PRIVATECODE", "010-9876-5432", "계약직", DATA.employee_code):
            self.assertNotIn(secret, repr(stored))
            self.assertNotIn(secret, repr(rows))

    def test_preexisting_employee_audit_pii_and_malicious_values_never_rendered(self):
        from app.repositories.audit_repository import AuditRepository
        from app.models.audit import AuditActor
        from app.database.connection import get_connection
        from contextlib import closing
        from uuid import uuid4
        secret = "legacy-private-secret"
        raw = dict(employee_code=secret, position=secret, name=secret, phone=secret,
                   hired_on=secret, resigned_on=secret, status=secret,
                   _changed_fields=["name", "position", "phone", secret, {"x":secret}])
        employee_id = str(uuid4())
        with closing(get_connection(self.db)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            AuditRepository(conn).append(branch_id="b", actor=AuditActor.admin(self.owner.admin_id),
                    action="UPDATE", table="employees", target_id=employee_id,
                    before=raw, after=raw, reason=secret)
            conn.commit()
        row, = self.audit()
        self.assertNotIn(secret, repr(row))
        self.assertIn("이름 (값 비공개)", row.detail)
        self.assertIn("원문 비공개", row.reason)

    def test_status_changes_preserve_attendance_and_rfid_policy(self):
        e = self.service.register(DATA)
        self.assign(e.employee_id, self.owner.admin_id)
        self.assertEqual(self.tag(NOW, 100, "CHECK_IN").outcome, "CHECK_IN")
        with self.assertRaises(EmployeeStateError):
            self.service.update(e.employee_id, replace(e.as_input(), status="INACTIVE"), expected_revision=1)
        self.assertEqual(self.tag(NOW+600, 700, "CHECK_OUT").outcome, "CHECK_OUT")
        history = self.query("SELECT * FROM attendance_records")
        e = self.service.update(e.employee_id, replace(e.as_input(), status="INACTIVE"), expected_revision=1)
        blocked = self.tag(NOW+1000, 1100, "CHECK_IN")
        self.assertEqual(blocked.outcome, "INACTIVE")
        with self.assertRaises(EmployeeStateError):
            self.service.update(e.employee_id, replace(e.as_input(), status="RESIGNED", resigned_on="2026-12-29"),
                                expected_revision=e.revision)
        self.write("UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason='fixture' WHERE assignment_id='as'",
                   (NOW+1001, self.owner.admin_id))
        with self.assertRaises(EmployeeValidationError):
            self.service.update(e.employee_id, replace(e.as_input(), status="RESIGNED"),
                                expected_revision=e.revision)
        self.service.update(e.employee_id, replace(e.as_input(), status="RESIGNED", resigned_on="2026-12-29"),
                            expected_revision=e.revision)
        self.assertEqual(self.query("SELECT * FROM attendance_records"), history)
        self.assertEqual(len(self.audit()), 3)
        self.integrity()


class EmployeePageLogicTests(unittest.TestCase):
    """Exercise actual page callbacks without constructing a Tk interpreter."""
    def setUp(self):
        if tk is None:
            self.skipTest("Tkinter unavailable")
        from app.gui.pages.employees import EmployeesPage
        self.page = object.__new__(EmployeesPage)
        self.page._visible = True
        self.page.theme = Mock()
        self.page._branch = ("BR", "Test")
        self.page.operation = Mock()
        self.page.authorize = Mock()
        self.page.form = Mock()
        self.form = self.page.form
        self.form.saving = False
        self.form.employee = None
        self.form.data.return_value = replace(DATA, workplace_code="SS_GN1")
        self.page._close_form = Mock()
        self.page.keyword = Mock()
        self.page.status = Mock()
        self.page.refresh = Mock(return_value=True)
        self.page._rows = {}
        self.page._message = Mock()
        self.page._auth_failed = Mock()
        self.result = Mock(employee_code=DATA.employee_code, employee_id="created-id")
        self.page.operation.return_value = self.result

    def test_save_confirmation_is_required_and_submit_once(self):
        with patch("app.gui.pages.employees.confirm_save", return_value=False):
            self.assertFalse(self.page.save())
        self.page.operation.assert_not_called()
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(self.page.save())
        from app.services.employee_policy import normalize_employee
        self.page.operation.assert_called_once_with("register", normalize_employee(replace(DATA, workplace_code="SS_GN1")))
        self.page._close_form.assert_called_once()
        self.page.keyword.set.assert_called_once_with(DATA.employee_code)

    def test_invalid_input_does_not_open_confirmation(self):
        self.form.data.return_value = replace(DATA, name="")
        with patch("app.gui.pages.employees.confirm_save") as confirm:
            self.assertFalse(self.page.save())
        confirm.assert_not_called()
        self.page.operation.assert_not_called()
        self.assertFalse(self.form.saving)
        self.assertEqual(self.form.set_error.call_args.args[1], "name")

    def test_session_expiry_or_navigation_in_confirmation_does_not_write(self):
        def navigate(*_):
            self.page._visible = False
            self.page.form = None
            return True
        with patch("app.gui.pages.employees.confirm_save", side_effect=navigate):
            self.assertFalse(self.page.save())
        self.page.operation.assert_not_called()

    def test_auth_rechecked_after_confirmation(self):
        from app.models.auth import SessionExpired
        self.page.authorize.side_effect = [None, SessionExpired()]
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertFalse(self.page.save())
        self.page.operation.assert_not_called()
        self.page._auth_failed.assert_called_once()

    def test_update_conflict_reports_requery_and_only_expected_revision(self):
        from app.models.employee import Employee, EmployeeConflict
        e = Employee("id", "b", "BR", DATA.employee_code, DATA.name, DATA.phone,
                     DATA.position, DATA.hired_on, None, "ACTIVE", 1, 1, 7)
        self.form.employee = e
        self.form.data.return_value = replace(e.as_input(), name="Edited")
        self.page.operation.side_effect = EmployeeConflict()
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertFalse(self.page.save())
        self.assertEqual(self.page.operation.call_args.kwargs, {"expected_revision": 7})
        self.assertEqual(self.page.operation.call_args.args[:2], ("update", "id"))
        self.assertIn("다시 조회", self.form.set_error.call_args.args[0])
        self.page._close_form.assert_not_called()


@unittest.skipIf(tk is None, "Tkinter unavailable")
class EmployeeRealGuiTests(Fixture):
    VERSION = 4

    def setUp(self):
        super().setUp()
        self.owner, self.access = self.setup_admin()
        self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        self.auth_obj = self.access.auth
        self.auth_obj.logout()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.addCleanup(self.close)
        self.callback_errors = []
        self.root.report_callback_exception = lambda *args: self.callback_errors.append(args)
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        self.controller = AuthController(self.root, self.auth_obj, initial="employees",
            context=AdminContext(AdminSettings(self.db, "BR"), self.auth_obj))

    def close(self):
        if hasattr(self, "controller"):
            try:
                self.controller.close()
            except tk.TclError:
                pass
        self.assertFalse(self.callback_errors)

    def login(self, username="owner", password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username, password))
        self.root.update()
        return self.controller.app, self.controller.app.pages["employees"]

    def fill(self, form, *, code="G001", name="Test Employee"):
        for key, value in (("employee_code", code), ("name", name), ("phone", "010-1234-5678"),
                           ("position", "아르바이트"), ("workplace_code", "슈퍼스타코인 강남 1호점"), ("hired_on", "2026-01-01")):
            form.values[key].set(value)

    def rows(self):
        return self.query("SELECT employee_code,name,phone,position,status,resigned_on,revision FROM employees ORDER BY employee_code")

    def select(self, page):
        row, = page.table.tree.get_children()
        page.table.tree.selection_set(row)
        self.root.update()
        self.assertTrue(page.open_selected())
        return page.form

    def test_create_cancel_edit_confirmation_and_audit(self):
        app, page = self.login()
        page.new_button.invoke()
        form = page.form
        self.assertEqual(str(form.fields["workplace_code"].cget("state")), "readonly")
        self.assertEqual(form.values["status"].get(), "재직")
        self.fill(form)
        with patch("app.gui.pages.employees.confirm_save", return_value=False):
            self.assertFalse(page.save())
        self.assertEqual(self.rows(), [])
        page.cancel()
        self.assertIsNone(page.form)
        page.open_new()
        self.fill(page.form)
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        self.assertEqual(self.rows(), [("G001","Test Employee","010-1234-5678","아르바이트","ACTIVE",None,1)])
        form = self.select(page)
        form.values["name"].set("Changed")
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        self.assertEqual(self.rows()[0][1], "Changed")
        self.assertEqual(self.rows()[0][-1], 2)
        app.show_page("audit")
        audit = app.pages["audit"]
        audit.category.set("직원 관리")
        self.assertTrue(audit.refresh())
        self.assertEqual(len(audit.table.tree.get_children()), 2)
        self.assertNotIn("Changed", repr(audit._rows))

    def test_profile_dropdown_phone_validation_and_delete(self):
        from app.models.employee import EMPLOYEE_POSITIONS, WORKPLACES
        _, page = self.login()
        page.open_new()
        form = page.form
        self.assertEqual(tuple(form.fields["position"]["values"]), EMPLOYEE_POSITIONS)
        self.assertEqual(tuple(form.fields["workplace_code"]["values"]), tuple(WORKPLACES.values()))
        self.fill(form)
        form.values["phone"].set("01000000000000")
        with patch("app.gui.pages.employees.confirm_save") as confirm:
            self.assertFalse(page.save())
        confirm.assert_not_called()
        form.values["phone"].set("08012345678")
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        self.assertEqual(self.rows()[0][2], "080-1234-5678")
        self.assertEqual(self.query("SELECT workplace_code FROM employees"), [("SS_GN1",)])
        row, = page.table.tree.get_children()
        page.table.tree.selection_set(row)
        self.root.update()
        with patch("app.gui.pages.employees.confirm_delete", return_value=False):
            self.assertFalse(page.delete_selected())
        self.assertEqual(len(page.table.tree.get_children()), 1)
        with patch("app.gui.pages.employees.confirm_delete", return_value=True):
            self.assertTrue(page.delete_selected())
        self.assertFalse(page.table.tree.get_children())
        self.assertEqual(self.query("SELECT count(*) FROM employees WHERE deleted_at IS NOT NULL"), [(1,)])

    def test_validation_duplicate_and_conflict(self):
        app, page = self.login()
        page.open_new()
        with patch("app.gui.pages.employees.confirm_save") as confirm:
            self.assertFalse(page.save())
            confirm.assert_not_called()
        self.fill(page.form)
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        page.open_new()
        self.fill(page.form)
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertFalse(page.save())
        self.assertIn("사번", page.form.error.cget("text"))
        page.cancel()
        form = self.select(page)
        form.values["name"].set("Stale")
        svc = EmployeeService(app.session_access)
        current = svc.get_by_code("G001")
        svc.update(current.employee_id, replace(current.as_input(), name="Concurrent"), expected_revision=current.revision)
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertFalse(page.save())
        self.assertIn("다시 조회", page.form.error.cget("text"))
        self.assertEqual(self.rows()[0][1], "Concurrent")

    def test_general_admin_status_and_future_calendar(self):
        app, page = self.login("manager", NEW_PASSWORD)
        self.assertNotIn("audit", app.nav_buttons)
        page.open_new()
        form = page.form
        self.fill(form)
        popup = form.pickers[0].open()
        self.assertTrue(popup.navigate(1))
        popup.destroy()
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        form = self.select(page)
        form.values["status"].set("퇴직")
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertFalse(page.save())  # missing date
            form.values["resigned_on"].set("2026-12-29")
            self.assertTrue(page.save())
        self.assertEqual(self.rows()[0][4:6], ("RESIGNED", "2026-12-29"))

    def test_navigation_discards_pending_form_and_calendar(self):
        app, page = self.login()
        page.open_new()
        self.fill(page.form)
        popup = page.form.pickers[0].open()
        app.show_page("home")
        self.root.update()
        self.assertFalse(popup.winfo_exists())
        self.assertIsNone(page.form)
        self.assertFalse(page._rows)
        self.assertEqual(self.rows(), [])
        app.show_page("employees")
        self.assertTrue(page.open_new())
        self.assertEqual(page.form.values["name"].get(), "")

    def test_expiry_during_confirmation_never_writes(self):
        app, page = self.login()
        page.open_new()
        self.fill(page.form)
        def expire(*args):
            self.elapsed += 11
            self.controller._check_session(self.controller._session_access)
            return True
        with patch("app.gui.pages.employees.confirm_save", side_effect=expire):
            self.assertFalse(page.save())
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertEqual(self.rows(), [])
        self.assertIsNone(page.form)

class V2EmployeeViewTests(Fixture):
    def test_v2_employee_branch_requires_migration(self):
        from app.models.employee import EmployeeUnavailable
        _, access = self.setup_admin()
        with self.assertRaises(EmployeeUnavailable):
            EmployeeService(access).branch_info()


if __name__ == "__main__":
    unittest.main()
