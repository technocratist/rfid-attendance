"""STEP 19.20: v7 employee-to-contract acceptance and preservation tests.

Every scenario uses a disposable migrated SQLite database. No production
configuration, employee data, real RFID device or system clock is changed.
"""
from dataclasses import replace
from datetime import date
import unittest
from unittest.mock import Mock, patch

from app.gui.employee_roster import COLUMNS
from app.gui.pages.employees import EmployeeForm, EmployeesPage
from app.models.auth import AdminPermissionDenied, SessionRequired
from app.models.employee import (
    DuplicateEmployeeCode, EmployeeConflict, EmployeeNotFound,
    EmployeeStateError, EmployeeValidationError, WORKPLACES,
)
from app.models.employment_term import (
    EmploymentTermConflict, EmploymentTermNotFound, EmploymentTermOverlap,
    EmploymentTermUnavailable,
)
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.admin_session_access import AdminSessionAccess
from app.services.backup_service import create_snapshot, restore_snapshot
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from app.services.variable_schedule_policy import parse_shift

from test_admin_contract_acceptance import configure_fixed
from test_admin_contract_integration_v7 import form_for, save
from test_admin_employee_management import NOW
from test_admin_employee_roster import RosterFixture, DETAILED, VARIABLE, cells
from test_admin_employment_terms import PROFILE
from test_admin_login import NEW_PASSWORD, PASSWORD, tk


def codes(page):
    return [item.employee.employee_code for item in page.items]


class EmployeeContractIntegrationTests(RosterFixture):
    def state(self):
        return {table: self.query(f"SELECT * FROM {table} ORDER BY rowid")
                for table in ("employees", "employment_terms", "employment_variable_shifts",
                              "attendance_records")
                } | {"audit": self.query("SELECT * FROM audit_logs WHERE target_table IN "
                                         "('employees','employment_terms') ORDER BY rowid")}

    def test_registration_edit_status_contract_history_roster_and_audit(self):
        a = self.employee("001", name="PRIVATE ALPHA", phone="01012345678",
                          position="계약직")
        b = self.employee("002", name="Alpha B", position="계약직")
        self.assertEqual(a.phone, "010-1234-5678")
        member = self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        auth = self.auth()
        manager = AdminSessionAccess(auth, auth.login("manager", NEW_PASSWORD))
        staff = EmployeeService(manager)
        a = staff.update(a.employee_id, replace(a.as_input(), name="PRIVATE EDITED",
                         workplace_code="BT_GN1"), expected_revision=a.revision)
        a = staff.update(a.employee_id, replace(a.as_input(), status="INACTIVE"),
                         expected_revision=a.revision)
        self.assertEqual(codes(self.terms.roster(status="INACTIVE")), ["001"])
        a = staff.update(a.employee_id, replace(a.as_input(), status="ACTIVE"),
                         expected_revision=a.revision)
        eid = a.employee_id
        first = self.terms.register(eid, DETAILED)
        corrected = self.terms.update(first.term_id, replace(first.as_input(), hourly_wage_krw=12500),
                                      expected=first)
        second = self.terms.change(first.term_id, replace(
            VARIABLE, effective_from="2027-02-01", effective_to="2027-04-01",
            variable_shifts=(parse_shift("2027-02-03", "22:00", "06:00", "01:00", "01:30"),)),
            expected=corrected)
        third = self.terms.renew(second.term_id, replace(DETAILED, effective_from="2027-04-01",
                                  effective_to="2027-07-01", hourly_wage_krw=15000), expected=second)
        self.terms.register(b.employee_id, replace(DETAILED, hourly_wage_krw=14000))
        historical = self.terms.get(first.term_id)
        self.assertEqual(historical.as_input(), replace(corrected.as_input(), effective_to="2027-02-01"))
        self.assertEqual(self.terms.get(second.term_id), second)
        self.assertEqual(self.terms.history(eid).items, (third, second, historical))
        for day, expected in (("2027-01-31", historical), ("2027-02-01", second),
                              ("2027-03-31", second), ("2027-04-01", third),
                              ("2027-07-01", None)):
            with self.subTest(day=day):
                self.mock_clock.return_value = date.fromisoformat(day)
                self.assertEqual(self.terms.applicable(eid, day), expected)
                self.assertEqual(self.roster_by_code()["001"].current, expected)
        self.mock_clock.return_value = date(2027, 1, 15)
        before = self.state()
        self.assertEqual(codes(self.terms.roster(keyword="private", search_target="name",
                         workplace="BT_GN1", position="계약직", status="ACTIVE")), ["001"])
        self.assertEqual(codes(self.terms.roster(keyword="001", search_target="code")), ["001"])
        self.assertEqual(codes(self.terms.roster(keyword="12345678", search_target="phone",
                         workplace="BT_GN1")), ["001"])
        self.assertEqual(codes(self.terms.roster(sort_by="wage")), ["001", "002"])
        self.assertEqual(codes(self.terms.roster(sort_by="wage", descending=True)), ["002", "001"])
        self.assertEqual(cells(self.roster_by_code()["001"])["weekly"], "19:30 / 3일 / 월·화·수")
        rows = AdminAuditQueryService(self.access).load(AuditQuery(employee_id=eid)).rows
        self.assertCountEqual([r.reason for r in rows], [
            "직원 신규 등록", "직원 기본 정보 수정", "직원 재직 상태 변경", "직원 재직 상태 변경",
            "근로계약 신규 등록", "근로계약 정보 정정", "근로계약 조건 변경 (이전 계약 종료)",
            "근로계약 조건 변경", "근로계약 갱신"])
        self.assertEqual(self.query("SELECT count(*) FROM audit_logs WHERE target_id=? AND admin_id=?",
                                   (eid, member.admin_id)), [(3,)])
        self.assertNotIn("PRIVATE", repr(rows))
        self.assertNotIn("010-1234-5678", repr(rows))
        self.assertEqual(self.state(), before)
        self.integrity()

    def test_failed_input_stale_versions_and_overlapping_contracts_do_not_write(self):
        a = self.employee("001")
        self.employee("002")
        first = self.terms.register(a.employee_id, DETAILED)
        changed = self.employees.update(a.employee_id, replace(a.as_input(), name="Changed"),
                                        expected_revision=a.revision)
        corrected = self.terms.update(first.term_id, replace(first.as_input(), hourly_wage_krw=12600),
                                      expected=first)
        before = self.state()
        for error, operation in (
            (DuplicateEmployeeCode, lambda: self.employee("001")),
            (EmployeeValidationError, lambda: self.employee("003", phone="01000000000000")),
            (EmployeeConflict, lambda: self.employees.update(a.employee_id, a.as_input(),
                                                             expected_revision=a.revision)),
            (EmploymentTermOverlap, lambda: self.terms.register(a.employee_id, DETAILED)),
            (EmploymentTermConflict, lambda: self.terms.update(first.term_id, first.as_input(),
                                                              expected=first)),
        ):
            with self.subTest(error=error.__name__), self.assertRaises(error):
                operation()
            self.assertEqual(self.state(), before)
        self.assertEqual(self.employees.get(a.employee_id), changed)
        self.assertEqual(self.terms.current(a.employee_id), corrected)
        self.integrity()

    def test_renewal_failure_rolls_back_old_contract_new_shifts_and_audit(self):
        a = self.employee("001")
        old = self.terms.register(a.employee_id, DETAILED)
        before = self.state()
        data = replace(VARIABLE, effective_from="2027-02-01",
                       variable_shifts=(parse_shift("2027-02-03", "22:00", "06:00", "01:00", "01:30"),))
        # Force failure on the new contract's audit insert, after the old
        # contract has been shortened and the variable shift inserted.
        self.write("""CREATE TRIGGER step1920_reject_renew BEFORE INSERT ON audit_logs
                      WHEN NEW.target_table='employment_terms' AND NEW.action='CREATE'
                      AND NEW.reason='근로계약 갱신'
                      BEGIN SELECT RAISE(ABORT,'fixture renewal failure'); END""")
        try:
            with self.assertRaises(EmploymentTermUnavailable):
                self.terms.renew(old.term_id, data, expected=old)
            self.assertEqual(self.state(), before)
            self.assertEqual(self.terms.get(old.term_id), old)
        finally:
            self.write("DROP TRIGGER step1920_reject_renew")
        new = self.terms.renew(old.term_id, data, expected=old)
        self.assertEqual(self.terms.get(old.term_id).effective_to, "2027-02-01")
        self.assertEqual(new.variable_shifts, data.variable_shifts)
        self.assertEqual(self.terms.history(a.employee_id).total, 2)
        self.integrity()

    def test_open_rfid_guard_status_delete_and_historical_preservation(self):
        a = self.employee("001")
        self.terms.register(a.employee_id, DETAILED)
        self.assign(a.employee_id, self.owner.admin_id)
        self.assertEqual(self.tag(NOW, 100, "CHECK_IN").outcome, "CHECK_IN")
        before = self.state()
        with self.assertRaises(EmployeeStateError):
            self.employees.update(a.employee_id, replace(a.as_input(), status="INACTIVE"),
                                  expected_revision=a.revision)
        with self.assertRaises(EmployeeStateError):
            self.employees.delete(a.employee_id, expected_revision=a.revision)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.tag(NOW+600, 700, "CHECK_OUT").outcome, "CHECK_OUT")
        completed = self.query("SELECT * FROM attendance_records")
        contracts = self.query("SELECT * FROM employment_terms")
        a = self.employees.update(a.employee_id, replace(a.as_input(), status="INACTIVE"),
                                  expected_revision=a.revision)
        self.assertEqual(self.tag(NOW+700, 800, "CHECK_IN").outcome, "INACTIVE")
        with self.assertRaises(EmployeeStateError):
            self.employees.update(a.employee_id, replace(a.as_input(), status="RESIGNED",
                                  resigned_on="2027-04-01"), expected_revision=a.revision)
        self.write("UPDATE card_assignments SET returned_at=?,returned_by=?,return_reason='fixture' "
                   "WHERE assignment_id='as'", (NOW+1000, self.owner.admin_id))
        a = self.employees.update(a.employee_id, replace(a.as_input(), status="RESIGNED",
                                  resigned_on="2027-04-01"), expected_revision=a.revision)
        self.assertEqual(codes(self.terms.roster(status="RESIGNED")), ["001"])
        self.employees.delete(a.employee_id, expected_revision=a.revision)
        self.assertEqual(self.terms.roster().total, 0)
        self.assertEqual(self.query("SELECT * FROM attendance_records"), completed)
        self.assertEqual(self.query("SELECT * FROM employment_terms"), contracts)
        with self.assertRaises(DuplicateEmployeeCode):
            self.employee("001")
        self.integrity()

    def test_general_admin_isolation_and_session_expiry(self):
        a = self.employee("001")
        term = self.terms.register(a.employee_id, DETAILED)
        self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        auth = self.auth()
        general = AdminSessionAccess(auth, auth.login("manager", NEW_PASSWORD))
        self.assertEqual(EmploymentTermService(general).current(a.employee_id), term)
        with self.assertRaises(AdminPermissionDenied):
            AdminAuditQueryService(general).load(AuditQuery(employee_id=a.employee_id))
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        other_auth = self.auth("OTHER")
        other = AdminSessionAccess(other_auth, other_auth.login("manager", NEW_PASSWORD))
        other_employees = EmployeeService(other)
        foreign = other_employees.register(replace(PROFILE, employee_code="001"))
        self.assertEqual(codes(EmploymentTermService(other).roster()), ["001"])
        with self.assertRaises(EmployeeNotFound):
            other_employees.get(a.employee_id)
        with self.assertRaises(EmploymentTermNotFound):
            EmploymentTermService(other).get(term.term_id)
        self.assertNotEqual(foreign.employee_id, a.employee_id)
        before = self.state()
        self.elapsed += 11
        for fn in (lambda: self.employees.update(a.employee_id, a.as_input(), expected_revision=a.revision),
                   lambda: self.terms.renew(term.term_id, term.as_input(), expected=term),
                   self.terms.roster,
                   lambda: AdminAuditQueryService(self.access).load(AuditQuery(employee_id=a.employee_id))):
            with self.assertRaises(SessionRequired):
                fn()
        self.assertEqual(self.state(), before)
        self.integrity()

    def test_backup_restore_preserves_v7_employee_contract_and_audit_snapshot(self):
        a = self.employee("001")
        term = self.terms.register(a.employee_id, VARIABLE)
        self.terms.renew(term.term_id, replace(DETAILED, effective_from="2027-03-01",
                                              effective_to=None), expected=term)
        result = create_snapshot(self.db, self.folder / "snapshots")
        target = self.folder / "restored.db"
        restore_snapshot(result.snapshot.folder, target)
        self.assertEqual(self.query("PRAGMA user_version", db=target), [(7,)])
        self.assertEqual(self.query("PRAGMA integrity_check", db=target), [("ok",)])
        self.assertEqual(self.query("PRAGMA foreign_key_check", db=target), [])
        for table in ("employees", "employment_terms", "employment_variable_shifts", "audit_logs"):
            sql = f"SELECT * FROM {table} ORDER BY rowid"
            self.assertEqual(self.query(sql, db=target), self.query(sql), table)


@unittest.skipIf(tk is None, "Tkinter unavailable")
class HeadlessWorkflowTests(RosterFixture):
    def test_form_save_to_roster_and_contract_audit_workflow(self):
        interp = tk.Tcl()
        page = object.__new__(EmployeesPage)
        page._visible = True
        page.operation = lambda method, *a, **kw: getattr(self.employees, method)(*a, **kw)
        page.term_operation = lambda method, *a, **kw: getattr(self.terms, method)(*a, **kw)
        page.authorize = self.access.require_session
        page._rows, page._criteria = {}, {}
        page._filters = ("", None)
        page._branch, page._offset, page._total = ("BR", "Test"), 0, 0
        page.form = page.terms_view = page.audit_view = page._delete_pending = None
        page.theme = Mock()
        page._buttons = Mock()
        page.branch_label, page.message, page.list_panel = Mock(), Mock(), Mock()
        page.table = Mock()
        page.table.set_rows.side_effect = lambda rows: setattr(page, "rendered", dict(rows))
        for field, val in (("keyword", ""), ("status", "전체"), ("search_target", "전체"),
                           ("workplace", "전체"), ("position", "전체")):
            setattr(page, field, tk.StringVar(interp, value=val))
        form = object.__new__(EmployeeForm)
        form.employee = None
        form.saving = False
        form.values = {k: tk.StringVar(interp, value=v) for k, v in dict(
            employee_code="001", name="Alpha", phone="01012345678", position="계약직",
            workplace_code=WORKPLACES["SS_GN1"], hired_on="2026-01-01", status="재직",
            resigned_on="").items()}
        form.close_calendars, form.set_error, form.save_button, form.destroy = Mock(), Mock(), Mock(), Mock()
        page.form = form
        with patch("app.gui.pages.employees.confirm_save", return_value=False):
            self.assertFalse(page.save())
        self.assertEqual(self.terms.roster().total, 0)
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        a = self.employees.get_by_code("001")
        self.assertEqual(a.phone, "010-1234-5678")
        self.assertEqual(page.keyword.get(), "001")
        self.assertEqual(set(page.rendered), {a.employee_id})
        contract = form_for(interp, a, None, "new")
        configure_fixed(contract, clocks=("10:00", "17:00", "13:00", "13:30"))
        contract.values["effective_to"].set("2027-03-31")
        first, _ = save(self.terms, self.access, a, contract, "register")
        contract = form_for(interp, a, first, "change")
        self.assertTrue(contract.select_revision_mode("renew"))
        contract.values["effective_to"].set("2027-06-30")
        contract.values["hourly_wage_krw"].set("15000")
        renewed, _ = save(self.terms, self.access, a, contract, "renew")
        b = self.employee("002", name="Alpha B", position="계약직")
        self.terms.register(b.employee_id, replace(DETAILED, hourly_wage_krw=14000))
        page.keyword.set("Alpha")
        page.search_target.set("이름")
        page.workplace.set(WORKPLACES["SS_GN1"])
        page.position.set("계약직")
        page.status.set("재직")
        self.assertTrue(page.refresh())
        self.assertTrue(page.sort_column("wage"))
        self.assertEqual(list(page.rendered), [a.employee_id, b.employee_id])
        self.assertTrue(page.sort_column("wage"))
        self.assertEqual(list(page.rendered), [b.employee_id, a.employee_id])
        self.mock_clock.return_value = date(2027, 4, 1)
        self.assertTrue(page.refresh())
        values = dict(zip((c.key for c in COLUMNS), page.rendered[a.employee_id]))
        self.assertEqual(values["wage"], "15,000원")
        self.assertEqual(self.terms.current(a.employee_id), renewed)
        self.assertEqual(len(AdminAuditQueryService(self.access).load(
            AuditQuery(employee_id=a.employee_id)).rows), 3)
        self.integrity()


@unittest.skipIf(tk is None, "Tkinter unavailable")
class RealEmployeeContractWorkflowTests(RosterFixture):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.addCleanup(lambda: self.assertFalse(self.errors))
        self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        self.access.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        self.controller = AuthController(self.root, self.access.auth, initial="employees",
            context=AdminContext(AdminSettings(self.db, "BR"), self.access.auth))
        self.addCleanup(self.controller.close)

    def login(self, username="owner", password=PASSWORD):
        self.assertIsNone(self.controller.submit_login(username, password))
        self.root.geometry("1200x800")
        self.root.update()
        return self.controller.app.pages["employees"]

    def register(self, page, code, name):
        self.assertTrue(page.open_new())
        for key, value in dict(employee_code=code, name=name, phone="01012345678",
            position="계약직", workplace_code=WORKPLACES["SS_GN1"], hired_on="2026-01-01").items():
            page.form.values[key].set(value)
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        self.root.update()
        return page._rows[page.table.tree.selection()[0]]

    def test_new_employee_through_contract_renewal_detail_and_audit_gui(self):
        page = self.login()
        a = self.register(page, "001", "Alpha")
        self.assertEqual(a.phone, "010-1234-5678")
        self.assertTrue(page.open_detail())
        detail = page.terms_view
        self.assertTrue(detail.open_new())
        form = detail.form
        form.values["hourly_wage_krw"].set("12000")
        form.values["effective_from"].set("2027-01-01")
        form.values["effective_to"].set("2027-03-31")
        configure_fixed(form, clocks=("10:00", "17:00", "13:00", "13:30"))
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=True):
            self.assertTrue(detail.save())
        first = detail._overview.current
        self.assertEqual(first.weekly_contract_seconds, 70200)
        detail.table.tree.selection_set(first.term_id)
        self.assertTrue(detail.open_change_or_renew())
        form = detail.form
        self.assertTrue(form.select_revision_mode("renew"))
        form.values["effective_to"].set("2027-06-30")
        form.values["hourly_wage_krw"].set("15000")
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=True):
            self.assertTrue(detail.save())
        self.assertEqual(detail._overview.current, first)
        self.assertEqual(detail._overview.history.total, 2)
        self.assertTrue(page._edit_from_detail())
        page.form.values["name"].set("Alpha edited")
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        self.assertIn("Alpha edited", detail.title_label.cget("text"))
        self.mock_clock.return_value = date(2027, 4, 1)
        self.assertTrue(detail.refresh())
        self.assertEqual(detail._overview.current.hourly_wage_krw, 15000)
        self.assertTrue(page._open_employee_audit())
        audit = page.audit_view
        self.assertEqual(len(audit._rows), 4)
        audit.category.set("근로계약 관리")
        self.assertTrue(audit.refresh())
        self.assertEqual(len(audit._rows), 2)
        row = next(iter(audit._rows.values()))
        audit.table.tree.selection_set(row.audit_id)
        audit._show_detail()
        self.assertIn(row.detail, audit.detail_text.get("1.0", "end"))
        self.assertTrue(page._return_from_audit())
        self.assertTrue(page._return_from_terms())
        b = self.register(page, "002", "Alpha B")
        page.keyword.set("Alpha")
        page.search_target.set("이름")
        page.position.set("계약직")
        page.workplace.set(WORKPLACES["SS_GN1"])
        page.status.set("재직")
        self.assertTrue(page.refresh())
        self.assertTrue(page.sort_column("wage"))
        self.assertEqual(page.table.tree.get_children(), (a.employee_id, b.employee_id))
        self.assertEqual(page.table.tree.set(a.employee_id, "wage"), "15,000원")
        page.table.tree.selection_set(a.employee_id)
        self.assertTrue(page.open_selected())
        page.form.values["status"].set("휴직 / 비활성")
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        page.status.set("휴직 / 비활성")
        self.assertTrue(page.refresh())
        self.assertEqual(page.table.tree.get_children(), (a.employee_id,))
        self.integrity()

    def test_general_admin_can_edit_but_cannot_open_audit_and_expiration_clears(self):
        page = self.login("manager", NEW_PASSWORD)
        a = self.register(page, "001", "General")
        self.assertTrue(page.open_detail())
        detail = page.terms_view
        self.assertIsNone(detail.employee_audit_button)
        self.assertFalse(page._open_employee_audit())
        self.assertTrue(page._edit_from_detail())
        page.form.values["name"].set("General edited")
        with patch("app.gui.pages.employees.confirm_save", return_value=True):
            self.assertTrue(page.save())
        self.assertIn("General edited", detail.title_label.cget("text"))
        self.elapsed += 11
        self.controller._check_session(self.controller._session_access)
        self.root.update()
        self.assertIsNone(self.controller.app)
        self.assertFalse(page._rows)
        self.assertIsNone(page.terms_view)
        self.integrity()


if __name__ == "__main__":
    unittest.main()
