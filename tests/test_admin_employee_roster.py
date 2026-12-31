"""STEP 19.15: authenticated roster, bulk contract reads and Treeview integration."""
from contextlib import closing
from dataclasses import replace
from datetime import date
import unittest
from unittest.mock import Mock, patch

from app.database.connection import get_connection
from app.gui.employee_roster import COLUMNS, row_values
from app.models.auth import SessionRequired
from app.models.employee import EmployeeValidationError
from app.models.employee_roster import EmployeeRosterItem
from app.models.employment_term import EmploymentTermInput
from app.repositories.employment_term_repository import EmploymentTermRepository
from app.services.admin_session_access import AdminSessionAccess
from app.services.contract_schedule_policy import parse_fixed_schedule
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from app.services.variable_schedule_policy import parse_shift
from test_admin_employee_management import Fixture
from test_admin_employment_terms import PROFILE, TERM
from test_admin_employment_conditions import FIXED
from test_admin_login import NEW_PASSWORD, PASSWORD, tk

AS_OF = date(2027, 1, 15)
CLOCK_PATCH = "app.services.employment_term_service.today_kst"
DETAILED = replace(FIXED, **parse_fixed_schedule(7, "10:00", "17:00", "13:00", "13:30"))
VARIABLE = EmploymentTermInput("2027-01-01", None, 13500, "VARIABLE",
    conditions_confirmed=1, variable_shifts=(
        parse_shift("2027-01-02", "18:00", "23:00", "20:00", "20:30"),
        parse_shift("2027-02-03", "22:00", "06:00", "01:00", "01:30"),
    ))


def cells(item, **kwargs):
    return dict(zip((column.key for column in COLUMNS), row_values(item, **kwargs), strict=True))


class RosterFixture(Fixture):
    VERSION = 7

    def setUp(self):
        super().setUp()
        self.owner, self.access = self.setup_admin()
        self.employees = EmployeeService(self.access)
        self.terms = EmploymentTermService(self.access)
        self.clock = patch(CLOCK_PATCH, return_value=AS_OF)
        self.mock_clock = self.clock.start()
        self.addCleanup(self.clock.stop)

    def employee(self, code, **changes):
        return self.employees.register(replace(PROFILE, employee_code=code, **changes))

    def roster_by_code(self, **opts):
        return {item.employee.employee_code: item for item in self.terms.roster(**opts).items}


class RosterServiceTests(RosterFixture):
    def test_current_term_only_boundaries_gap_future_and_open_ended(self):
        employee = self.employee("001")
        first = self.terms.register(employee.employee_id, DETAILED)
        future = self.terms.register(employee.employee_id, replace(
            DETAILED, effective_from="2027-05-01", effective_to=None, hourly_wage_krw=15000))
        never = self.employee("002")
        self.terms.register(never.employee_id, replace(DETAILED, effective_from="2027-06-01",
                                                       effective_to=None))
        for day, expected in (("2026-12-31", None), ("2027-01-01", first),
                              ("2027-03-31", first), ("2027-04-01", None),
                              ("2027-04-30", None), ("2027-05-01", future)):
            with self.subTest(day=day):
                self.mock_clock.return_value = date.fromisoformat(day)
                page = self.terms.roster()
                self.assertEqual(page.as_of, day)
                self.assertEqual(page.total, 2)
                self.assertEqual(page.items[0].employee, employee)
                self.assertEqual(page.items[0].current, expected)
                self.assertFalse(page.items[0].review_required)
                self.assertIsNone(page.items[1].current)
                self.assertEqual(self.terms.applicable(employee.employee_id, day), expected)

    def test_fixed_variable_legacy_and_no_term_projection(self):
        fixed = self.employee("001")
        variable = self.employee("002")
        legacy = self.employee("003")
        missing = self.employee("004", phone=None, position=None)
        night = self.employee("005")
        self.terms.register(fixed.employee_id, DETAILED)
        self.terms.register(variable.employee_id, VARIABLE)
        self.terms.register(legacy.employee_id, TERM)
        nocturnal = replace(FIXED, **parse_fixed_schedule(9, "22:00", "06:00", "01:00", "01:30"))
        self.terms.register(night.employee_id, nocturnal)
        rows = self.roster_by_code()
        f = cells(rows["001"])
        self.assertEqual(f["phone"], fixed.phone)
        self.assertEqual(f["workplace"], "슈퍼스타코인 강남 1호점")
        self.assertEqual(f["wage"], "12,000원")
        self.assertEqual(f["contract_end"], "2027-03-31")
        self.assertEqual(f["weekly"], "19:30 / 3일 / 월·화·수")
        self.assertEqual(f["work_hours"], "10:00 ~ 17:00")
        self.assertEqual(f["break_hours"], "13:00 ~ 13:30")
        self.assertEqual(f["daily"], "06:30 (휴게 00:30)")
        v = cells(rows["002"])
        self.assertEqual(v["contract_end"], "종료일 없음")
        self.assertEqual(v["schedule_type"], "변동근무")
        self.assertEqual(v["daily"], "일정 2일 등록")
        self.assertEqual(v["weekly"], "미확정")
        self.assertEqual(v["work_hours"], "날짜별 일정")
        self.assertEqual(cells(rows["003"])["schedule_type"], "미확정")
        self.assertEqual(cells(rows["003"])["wage"], "12,000원")
        m = cells(rows["004"])
        self.assertEqual(m["contract_status"], "현재 적용 없음")
        self.assertEqual(m["wage"], "—")
        self.assertEqual(m["phone"], "—")
        self.assertEqual(m["position"], "—")
        self.assertEqual(m["code"], missing.employee_code)
        self.assertEqual(cells(rows["005"])["work_hours"], "22:00 ~ 익일 06:00")
        self.assertEqual(cells(rows["005"])["break_hours"], "익일 01:00 ~ 익일 01:30")

    def test_resignation_and_future_hire_exclude_current_even_with_old_terms(self):
        resigned = self.employee("001")
        self.terms.register(resigned.employee_id, replace(DETAILED, effective_to=None))
        self.employees.update(resigned.employee_id, replace(resigned.as_input(),
                              status="RESIGNED", resigned_on="2027-01-14"),
                              expected_revision=resigned.revision)
        future = self.employee("002", hired_on="2027-02-01")
        self.terms.register(future.employee_id, replace(DETAILED, effective_from="2027-02-01"))
        rows = self.roster_by_code()
        self.assertEqual(cells(rows["001"])["status"], "퇴직")
        self.assertIsNone(rows["001"].current)
        self.assertIsNone(rows["002"].current)
        self.mock_clock.return_value = date(2027, 1, 14)
        self.assertIsNotNone(self.roster_by_code()["001"].current)

    def test_read_only_snapshot_search_pagination_and_refresh_after_change(self):
        employees = [self.employee(f"{n:03d}") for n in range(1, 4)]
        t = self.terms.register(employees[0].employee_id, DETAILED)
        before = self.query("SELECT * FROM audit_logs ORDER BY rowid")
        page = self.terms.roster(limit=2, offset=0)
        self.assertEqual((page.total, page.limit, page.offset), (3, 2, 0))
        self.assertEqual(tuple(i.employee for i in page.items), tuple(employees[:2]))
        self.assertEqual(self.terms.roster(limit=2, offset=2).items[0].employee, employees[2])
        self.assertEqual(self.terms.roster(keyword="001").total, 1)
        self.assertEqual(self.terms.roster(status="INACTIVE").total, 0)
        self.assertEqual(self.query("SELECT * FROM audit_logs ORDER BY rowid"), before)
        successor = self.terms.change(t.term_id, replace(t.as_input(),
            effective_from="2027-01-10", hourly_wage_krw=14200), expected=t)
        self.assertEqual(self.roster_by_code()["001"].current, successor)
        self.assertEqual(self.query("SELECT count(*) FROM employment_terms"), [(2,)])
        self.integrity()

    def test_sixty_employees_page_boundary_and_full_roster_count(self):
        employees = [self.employee(f"{n:03d}") for n in range(1, 61)]
        self.terms.register(employees[49].employee_id, DETAILED)
        self.terms.register(employees[50].employee_id, VARIABLE)
        first, second = self.terms.roster(), self.terms.roster(offset=50)
        self.assertEqual((first.total, len(first.items), second.total, len(second.items)), (60, 50, 60, 10))
        self.assertEqual([item.employee for item in first.items+second.items], employees)
        self.assertEqual(cells(first.items[-1])["wage"], "12,000원")
        self.assertEqual(cells(second.items[0])["wage"], "13,500원")

    def test_soft_delete_and_other_branch_not_exposed(self):
        a = self.employee("001")
        self.terms.register(a.employee_id, DETAILED)
        removed = self.employee("002")
        self.terms.register(removed.employee_id, DETAILED)
        self.employees.delete(removed.employee_id, expected_revision=removed.revision)
        self.write("INSERT INTO branches(branch_id,branch_code,name) VALUES('other','OTHER','Other')")
        self.access.register_additional_admin("manager", "Manager", NEW_PASSWORD, NEW_PASSWORD)
        auth = self.auth("OTHER")
        other = AdminSessionAccess(auth, auth.login("manager", NEW_PASSWORD))
        foreign = EmployeeService(other).register(replace(PROFILE, employee_code="001"))
        foreign_term = EmploymentTermService(other).register(foreign.employee_id,
                    replace(DETAILED, hourly_wage_krw=22222))
        rows = self.terms.roster().items
        self.assertEqual([r.employee for r in rows], [a])
        self.assertNotEqual(rows[0].current.hourly_wage_krw, 22222)
        foreign_rows = EmploymentTermService(other).roster().items
        self.assertEqual([(r.employee, r.current) for r in foreign_rows], [(foreign, foreign_term)])
        with closing(get_connection(self.db, read_only=True)) as conn:
            terms, ambiguous = EmploymentTermRepository(conn).applicable_many(
                "b", (a.employee_id, removed.employee_id, foreign.employee_id), AS_OF.isoformat())
            self.assertEqual(set(terms), {a.employee_id})
            self.assertFalse(ambiguous)

    def test_ambiguous_legacy_term_reviews_single_row_not_guessed(self):
        a = self.employee("001")
        b = self.employee("002")
        term = self.terms.register(a.employee_id, DETAILED)
        other = self.terms.register(b.employee_id, DETAILED)
        trigger = self.query("SELECT sql FROM sqlite_schema WHERE name='employment_terms_overlap_insert'")[0][0]
        self.write("DROP TRIGGER employment_terms_overlap_insert")
        self.write("""INSERT INTO employment_terms(term_id,employee_id,effective_from,effective_to,
                 hourly_wage_krw,schedule_type) VALUES('overlap',?,'2027-01-02',NULL,99999,'VARIABLE')""",
                 (a.employee_id,))
        self.write(trigger)
        rows = self.roster_by_code()
        self.assertTrue(rows["001"].review_required)
        self.assertIsNone(rows["001"].current)
        self.assertEqual(cells(rows["001"])["contract_status"], "검토 필요")
        self.assertEqual(cells(rows["001"])["wage"], "—")
        self.assertEqual(rows["002"].current, other)
        self.assertNotEqual(term.term_id, "overlap")

    def test_invalid_existing_term_matches_detail_review_policy(self):
        a = self.employee("001")
        term = self.terms.register(a.employee_id, DETAILED)
        # Employee hire date was corrected after the contract was recorded.
        self.employees.update(a.employee_id, replace(a.as_input(), hired_on="2027-01-02"),
                              expected_revision=a.revision)
        row = self.terms.roster().items[0]
        self.assertTrue(row.review_required)
        self.assertIsNone(row.current)
        view = self.terms.overview(a.employee_id)
        self.assertTrue(view.current_review_required)
        self.assertEqual(view.history.items, (term,))

    def test_batched_contract_query_and_calendar_detail_query(self):
        employees = [self.employee(f"{n:03d}") for n in range(1, 6)]
        expected = {e.employee_id: self.terms.register(e.employee_id, VARIABLE) for e in employees}
        with closing(get_connection(self.db, read_only=True)) as conn:
            repo = EmploymentTermRepository(conn)
            statements = []
            conn.set_trace_callback(statements.append)
            actual, ambiguous = repo.applicable_many("b", expected, AS_OF.isoformat())
            conn.set_trace_callback(None)
        self.assertEqual(actual, expected)
        self.assertFalse(ambiguous)
        self.assertEqual(len(statements), 2, statements)

    def test_read_validates_pagination_and_authentication_before_return(self):
        self.employee("001")
        for args in ({"limit": 0}, {"offset": -1}, {"status": "UNKNOWN"}, {"keyword": "x"*101}):
            with self.subTest(args=args), self.assertRaises(EmployeeValidationError):
                self.terms.roster(**args)
        self.elapsed += 11
        with self.assertRaises(SessionRequired):
            self.terms.roster()


class V4RosterCompatibilityTests(RosterFixture):
    VERSION = 4

    def test_schema_v4_legacy_summary_and_missing_contract(self):
        a = self.employee("001")
        self.employee("002")
        current = self.terms.register(a.employee_id, TERM)
        rows = self.roster_by_code()
        self.assertEqual(rows["001"].current, current)
        self.assertEqual(cells(rows["001"])["schedule_type"], "미확정")
        self.assertEqual(cells(rows["001"])["wage"], "12,000원")
        self.assertIsNone(rows["002"].current)
        self.assertEqual(self.query("PRAGMA user_version"), [(4,)])


class HeadlessPageTests(RosterFixture):
    def test_page_projection_stable_ids_and_legacy_actions(self):
        from app.gui.pages.employees import EmployeesPage
        a = self.employee("001")
        b = self.employee("002")
        self.terms.register(a.employee_id, DETAILED)
        page = object.__new__(EmployeesPage)
        page._visible = True
        page.terms_view = page.form = None
        page._rows = {}
        page.operation = Mock(side_effect=lambda method, *args, **kw:
                              getattr(self.employees, method)(*args, **kw))
        page.term_operation = Mock(side_effect=lambda method, *args, **kw:
                                   getattr(self.terms, method)(*args, **kw))
        page.branch_label = Mock()
        page.table = Mock()
        page.table.set_rows.side_effect = lambda rows: setattr(page, "rendered", tuple(rows))
        page._buttons = Mock()
        page._message = Mock()
        self.assertTrue(page._load("", None, 0))
        self.assertEqual(page._rows, {a.employee_id: a, b.employee_id: b})
        self.assertEqual([iid for iid, _ in page.rendered], [a.employee_id, b.employee_id])
        self.assertEqual(len(page.rendered[0][1]), len(COLUMNS))
        self.assertEqual(page.rendered[0][1][9], "12,000원")
        self.assertEqual(page.rendered[1][1][10], "현재 적용 없음")
        page.term_operation.assert_called_once_with("roster", keyword="", status=None, limit=50, offset=0)
        self.assertIn("2027-01-15 KST", page.branch_label.configure.call_args.kwargs["text"])

    def test_column_keys_width_and_missing_value_projection(self):
        a = self.employee("001")
        self.assertEqual(len(COLUMNS), 20)
        self.assertEqual(len({c.key for c in COLUMNS}), len(COLUMNS))
        self.assertTrue(all(not c.stretch and c.width >= c.minwidth for c in COLUMNS))
        self.assertGreater(sum(c.width for c in COLUMNS), 1900)
        row = cells(EmployeeRosterItem(a, None), contract_available=False)
        self.assertEqual(row["contract_status"], "조회 불가")
        self.assertEqual(row["wage"], "—")


@unittest.skipIf(tk is None, "Tkinter unavailable")
class RealRosterGuiTests(RosterFixture):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.addCleanup(lambda: self.assertFalse(self.errors))
        self.auth = self.access.auth

    def login(self):
        self.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        self.controller = AuthController(self.root, self.auth, initial="employees",
             context=AdminContext(AdminSettings(self.db, "BR"), self.auth))
        self.addCleanup(self.controller.close)
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.root.geometry("1200x720")
        self.root.update()
        return self.controller.app.pages["employees"]

    def test_real_treeview_columns_horizontal_vertical_scroll_resize_and_edit(self):
        a = self.employee("001")
        self.terms.register(a.employee_id, DETAILED)
        # Force a vertical scrollbar even in a large window.
        for n in range(2, 42):
            self.employee(f"{n:03d}")
        page = self.login()
        tree = page.table.tree
        self.assertEqual(tuple(tree["columns"]), tuple(c.key for c in COLUMNS))
        self.assertEqual(len(tree.get_children()), 41)
        self.assertEqual(tree.set(a.employee_id, "wage"), "12,000원")
        self.assertEqual(tree.set(a.employee_id, "weekly"), "19:30 / 3일 / 월·화·수")
        self.assertTrue(page.table.hscroll.winfo_ismapped())
        self.assertTrue(page.table.vscroll.winfo_ismapped())
        self.assertLess(page.table.winfo_reqwidth(), sum(c.width for c in COLUMNS))
        self.assertLess(self.root.minsize()[0], sum(c.width for c in COLUMNS))
        self.assertLess(tree.xview()[1], 1.0)
        self.assertLess(tree.yview()[1], 1.0)
        tree.xview_moveto(1.0)
        tree.yview_moveto(1.0)
        self.root.update()
        self.assertGreater(tree.xview()[0], 0)
        self.assertGreater(tree.yview()[0], 0)
        width = int(tree.column("name", "width"))
        tree.column("name", width=width+40)
        self.assertEqual(int(tree.column("name", "width")), width+40)
        tree.xview_moveto(0)
        tree.selection_set(a.employee_id)
        tree.see(a.employee_id)
        self.root.update()
        self.assertTrue(page.open_selected())
        self.assertEqual(page.form.employee, a)
        self.assertTrue(page.cancel())
        self.assertFalse(self.errors)

    def test_real_return_from_contract_panel_updates_current_wage(self):
        a = self.employee("001")
        first = self.terms.register(a.employee_id, DETAILED)
        page = self.login()
        tree = page.table.tree
        tree.selection_set(a.employee_id)
        self.root.update()
        self.assertTrue(page.open_terms())
        panel = page.terms_view
        panel.table.tree.selection_set(first.term_id)
        self.assertTrue(panel.open_correct())
        panel.form.values["hourly_wage_krw"].set("14900")
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=True):
            self.assertTrue(panel.save())
        self.assertTrue(page._return_from_terms())
        self.root.update()
        self.assertEqual(tree.set(a.employee_id, "wage"), "14,900원")
        self.assertEqual(tree.selection(), (a.employee_id,))
        self.assertFalse(self.errors)


if __name__ == "__main__":
    unittest.main()
