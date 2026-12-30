"""STEP 19.14.2.10 acceptance: schedule editor -> service -> SQLite -> audit.

Every case uses a disposable DB, never the project's real attendance database.
The headless cases exercise actual form callbacks using Tcl; desktop cases
exercise real Tk widgets, traces, buttons and navigation.
"""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from app.gui.employment_term_policy import weekly_label
from app.gui.variable_schedule_draft import month_cells
from app.services.admin_audit_query import AdminAuditQueryService, AuditQuery
from app.services.employee_service import EmployeeService
from app.services.employment_term_service import EmploymentTermService
from test_admin_contract_integration_v7 import form_for, panel_for, save
from test_admin_employee_management import Fixture, NOW
from test_admin_employment_terms import PROFILE
from test_admin_login import PASSWORD, tk

CLOCK_FIELDS = ("work_start_minute", "work_end_minute", "break_start_minute", "break_end_minute")


def configure_fixed(form, days=(0, 1, 2), clocks=("18:00", "23:30", "20:00", "20:30")):
    form.condition_values["schedule_type"].set("고정근무")
    form.condition_values["normal_worker_days_per_week"].set("5")
    for index, var in enumerate(form.weekday_vars):
        var.set(index in days)
    for field, value in zip(CLOCK_FIELDS, clocks):
        form.condition_values[field].set(value)


def configure_variable(form):
    form.condition_values["schedule_type"].set("변동근무")
    form.condition_values["normal_worker_days_per_week"].set("5")
    form.variable_summary_enabled.set(False)


class ContractAcceptanceFixture(Fixture):
    VERSION = 7

    def setUp(self):
        super().setUp()
        self.owner, self.access = self.setup_admin()
        self.employee = EmployeeService(self.access).register(PROFILE)
        self.service = EmploymentTermService(self.access)

    def snapshot(self):
        return {table: self.query(f"SELECT * FROM {table} ORDER BY rowid")
                for table in ("employment_terms", "employment_variable_shifts",
                              "attendance_records", "attendance_events", "audit_logs")}

    def contract_logs(self):
        return self.query("""SELECT action, admin_id, target_id, before_json, after_json, reason
                             FROM audit_logs WHERE target_table='employment_terms' ORDER BY rowid""")


@unittest.skipIf(tk is None, "Tkinter unavailable")
class HeadlessContractAcceptance(ContractAcceptanceFixture):
    def setUp(self):
        super().setUp()
        self.interp = tk.Tcl()

    def form(self, mode="new", original=None, last_day="2027-03-31"):
        form = form_for(self.interp, self.employee, original, mode)
        if mode == "new":
            form.values["effective_to"].set(last_day)
        return form

    def save(self, form, method="register"):
        return save(self.service, self.access, self.employee, form, method)[0]

    def assert_calculated(self, form, expected):
        form._sync_schedule_conditions()
        self.assertEqual({key: widget.configure.call_args.kwargs["text"]
                          for key, widget in form.calculated.items()}, expected)
        self.assertEqual(form.schedule_error.configure.call_args.kwargs["text"], "")

    def assert_rejected(self, form):
        before = self.snapshot()
        panel = panel_for(self.service, self.access, self.employee, form)
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=True) as confirm:
            self.assertFalse(panel.save())
        confirm.assert_not_called()
        panel.operation.assert_not_called()
        self.assertTrue(form.set_error.call_args.args[0])
        self.assertFalse(form.saving)
        self.assertIs(panel.form, form)
        self.assertEqual(self.snapshot(), before)
        self.integrity()

    def test_fixed_calculation_toggle_and_cross_midnight_saved_exactly(self):
        form = self.form()
        configure_fixed(form)
        self.assert_calculated(form, {
            "daily_scheduled_seconds": "5시간 30분", "daily_break_seconds": "0시간 30분",
            "daily_net_seconds": "5시간 0분", "weekly_contract_seconds": "15시간 0분",
        })
        for i, widget in enumerate(form.weekday_boxes):
            self.assertEqual(widget.configure.call_args.kwargs["style"],
                             "Admin.WeekdayOn.TButton" if i < 3 else "Admin.WeekdayOff.TButton")
        form.weekday_vars[3].set(True)
        form._sync_schedule_conditions()
        self.assertEqual(form.calculated["weekly_contract_seconds"].configure.call_args.kwargs["text"],
                         "20시간 0분")
        configure_fixed(form, (0, 3), ("22:00", "06:00", "01:00", "01:30"))
        self.assert_calculated(form, {
            "daily_scheduled_seconds": "8시간 0분", "daily_break_seconds": "0시간 30분",
            "daily_net_seconds": "7시간 30분", "weekly_contract_seconds": "15시간 0분",
        })
        self.assertIn("익일 06:00", form.clock_summary.configure.call_args.kwargs["text"])
        term = self.save(form)
        self.assertEqual(weekly_label(term), "15:00 / 2일 / 월·목")
        self.assertEqual(self.query("""SELECT work_weekday_mask, work_start_minute, work_end_minute,
            break_start_minute, break_end_minute, daily_scheduled_seconds, daily_break_seconds,
            weekly_contract_days, weekly_contract_seconds, normal_worker_days_per_week
            FROM employment_terms"""), [(9, 1320, 1800, 1500, 1530, 28800, 1800, 2, 54000, 5)])
        self.assertEqual(self.service.get(term.term_id), term)
        self.integrity()

    def test_fixed_invalid_ui_inputs_are_never_written(self):
        cases = (
            ("no days", (), ("09:00", "17:00", "", "")),
            ("malformed", (0,), ("9:00", "17:00", "", "")),
            ("hour out of range", (0,), ("24:00", "17:00", "", "")),
            ("minute out of range", (0,), ("09:60", "17:00", "", "")),
            ("zero duration", (0,), ("09:00", "09:00", "", "")),
            ("incomplete break", (0,), ("09:00", "17:00", "12:00", "")),
            ("break outside work", (0,), ("09:00", "17:00", "16:30", "17:30")),
            ("all break", (0,), ("09:00", "17:00", "09:00", "17:00")),
            ("overnight break outside", (0,), ("22:00", "06:00", "07:00", "07:30")),
            ("weekly over 40h", tuple(range(6)), ("09:00", "17:00", "", "")),
        )
        for name, days, clocks in cases:
            with self.subTest(name=name):
                form = self.form()
                configure_fixed(form, days, clocks)
                form._sync_schedule_conditions()
                self.assertTrue(form.schedule_error.configure.call_args.kwargs["text"])
                for widget in form.calculated.values():
                    self.assertEqual(widget.configure.call_args.kwargs["text"], "—")
                self.assert_rejected(form)

    def test_invalid_variable_calendar_entries_block_save(self):
        cases = (
            {"2027-01-07": ("", "", "", "")},
            {"2027-01-07": ("09:00", "17:00", "", "13:00")},
            {"2027-01-07": ("09:00", "17:00", "16:00", "18:00")},
            {"2026-12-31": ("09:00", "17:00", "", "")},
            {"2027-04-01": ("09:00", "17:00", "", "")},
            {"2027-01-31": ("22:00", "06:00", "", ""),
             "2027-02-01": ("05:59", "12:00", "", "")},
        )
        for shifts in cases:
            with self.subTest(shifts=shifts):
                form = self.form()
                configure_variable(form)
                for day, clocks in shifts.items():
                    form.draft.set(day, clocks)
                self.assert_rejected(form)

    def test_variable_month_totals_removal_and_boundary_are_independent_of_weekly(self):
        form = self.form()
        configure_variable(form)
        form.draft.set("2027-01-07", ("18:00", "23:00", "20:00", "20:30"))
        form.draft.set("2027-01-09", ("", "", "", ""))
        period = form._variable_period()
        self.assertEqual(form.draft.month_totals(2027, 1, period), (2, None, 1))
        form.draft.set("2027-01-09", None)
        form.draft.set("2027-01-31", ("22:00", "06:00", "01:00", "01:30"))
        form.draft.set("2027-02-01", ("06:00", "12:30", "", ""))
        self.assertEqual(form.draft.month_totals(2027, 1, period), (2, 43200, 0))
        self.assertEqual(form.draft.month_totals(2027, 2, period), (1, 23400, 0))
        result = self.save(form)
        self.assertIsNone(result.weekly_contract_seconds)
        self.assertIsNone(result.weekly_contract_days)
        self.assertEqual([(s.work_date, s.net_seconds) for s in result.variable_shifts],
                         [("2027-01-07", 16200), ("2027-01-31", 27000), ("2027-02-01", 23400)])
        self.assertEqual(self.service.get(result.term_id), result)
        self.integrity()

    def test_fixed_to_variable_change_audit_links_exact_snapshots_and_rfid_untouched(self):
        self.assign(self.employee.employee_id, self.owner.admin_id)
        self.assertEqual(self.tag(NOW, 100, "CHECK_IN").outcome, "CHECK_IN")
        self.assertEqual(self.tag(NOW+600, 700, "CHECK_OUT").outcome, "CHECK_OUT")
        original_rfid = {t: self.query(f"SELECT * FROM {t} ORDER BY rowid")
                         for t in ("attendance_records", "attendance_events")}
        form = self.form()
        configure_fixed(form, clocks=("10:00", "17:00", "13:00", "13:30"))
        term = self.save(form)
        form = self.form("change", term)
        form.values["effective_from"].set("2027-02-01")
        configure_variable(form)
        form.draft.set("2027-02-01", ("22:00", "06:00", "01:00", "01:30"))
        successor = self.save(form, "change")
        old = self.service.get(term.term_id)
        self.assertEqual(old.as_input(), replace(term.as_input(), effective_to="2027-02-01"))
        self.assertEqual(self.service.applicable(self.employee.employee_id, "2027-01-31"), old)
        self.assertEqual(self.service.applicable(self.employee.employee_id, "2027-02-01"), successor)
        logs = self.contract_logs()
        self.assertEqual([(r[0], r[1], r[2], r[5]) for r in logs], [
            ("CREATE", self.owner.admin_id, term.term_id, "근로계약 신규 등록"),
            ("UPDATE", self.owner.admin_id, term.term_id, "근로계약 조건 변경 (이전 계약 종료)"),
            ("CREATE", self.owner.admin_id, successor.term_id, "근로계약 조건 변경"),
        ])
        created = json.loads(logs[0][4])
        before, after = map(json.loads, logs[1][3:5])
        new = json.loads(logs[2][4])
        self.assertEqual(created["weekly_contract_seconds"], 70200)
        self.assertEqual(before["effective_to"], "2027-04-01")
        self.assertEqual(after["effective_to"], "2027-02-01")
        self.assertEqual(before["work_weekday_mask"], after["work_weekday_mask"])
        self.assertEqual(new["variable_shifts"], [{
            "work_date": "2027-02-01", "work_start_minute": 1320, "work_end_minute": 1800,
            "break_start_minute": 1500, "break_end_minute": 1530,
        }])
        results = AdminAuditQueryService(self.access).load(AuditQuery(category="employment_terms"))
        self.assertEqual(len(results.rows), 3)
        self.assertTrue(any("2027-02-01 22:00~익일 06:00" in r.detail for r in results.rows))
        self.assertTrue(any("19:30" in r.detail for r in results.rows))
        for table, rows in original_rfid.items():
            self.assertEqual(self.query(f"SELECT * FROM {table} ORDER BY rowid"), rows)
        self.integrity()

    def test_cancel_and_idle_expiration_during_confirmation_are_atomic(self):
        form = self.form()
        configure_variable(form)
        form.draft.set("2027-01-07", ("09:00", "17:00", "12:00", "13:00"))
        before = self.snapshot()
        panel = panel_for(self.service, self.access, self.employee, form)
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=False):
            self.assertFalse(panel.save())
        panel.operation.assert_not_called()
        self.assertEqual(self.snapshot(), before)

        def expire(*_):
            self.elapsed += 11
            return True

        with patch("app.gui.pages.employment_terms.confirm_save", side_effect=expire):
            self.assertFalse(panel.save())
        panel.operation.assert_not_called()
        panel._auth_failed.assert_called_once()
        # Auth may record a session-expiration audit separately; no business data changes.
        for table in before:
            if table != "audit_logs":
                self.assertEqual(self.query(f"SELECT * FROM {table} ORDER BY rowid"), before[table])
        self.assertEqual(self.contract_logs(), [])
        self.integrity()

    def test_duplicate_overlapping_contract_is_not_written_after_confirmation(self):
        form = self.form()
        configure_fixed(form)
        self.save(form)
        before = self.snapshot()
        form = self.form()
        configure_fixed(form, (0, 2))
        panel = panel_for(self.service, self.access, self.employee, form)
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=True) as confirm:
            self.assertFalse(panel.save())
        confirm.assert_called_once()
        panel.operation.assert_called_once()
        self.assertTrue(form.set_error.call_args.args[0])
        self.assertEqual(self.snapshot(), before)
        self.integrity()


@unittest.skipIf(tk is None, "Tkinter unavailable")
class DesktopContractAcceptance(ContractAcceptanceFixture):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.addCleanup(lambda: self.assertFalse(self.errors))
        self.access.auth.logout()
        from app.gui.auth_controller import AuthController
        from app.gui.context import AdminContext, AdminSettings
        auth = self.access.auth
        self.controller = AuthController(self.root, auth, initial="employees",
                                         context=AdminContext(AdminSettings(self.db, "BR"), auth))
        self.addCleanup(self.controller.close)
        self.assertIsNone(self.controller.submit_login("owner", PASSWORD))
        self.root.update()
        page = self.controller.app.pages["employees"]
        page.table.tree.selection_set(self.employee.employee_id)
        self.root.update()
        self.assertTrue(page.open_terms())
        self.panel = page.terms_view

    def new_form(self, last_day="2027-02-28"):
        self.assertTrue(self.panel.open_new())
        form = self.panel.form
        form.values["hourly_wage_krw"].set("12000")
        form.values["effective_from"].set("2027-01-01")
        form.values["effective_to"].set(last_day)
        self.root.update()
        return form

    def click_save(self):
        with patch("app.gui.pages.employment_terms.confirm_save", return_value=True):
            self.assertTrue(self.panel.save())
        self.root.update()
        self.assertIsNone(self.panel.form)
        self.assertFalse(self.errors)

    def test_real_fixed_toggle_live_calculation_and_reopen(self):
        form = self.new_form()
        configure_fixed(form, (), ("10:00", "17:00", "13:00", "13:30"))
        self.root.update()
        self.assertTrue(form.fixed_panel.winfo_ismapped())
        self.assertFalse(form.variable_calendar.winfo_ismapped())
        for i in (0, 1, 2, 3):
            form.weekday_boxes[i].invoke()
        form.weekday_boxes[3].invoke()
        self.root.update()
        self.assertEqual(form.weekday_boxes[0].cget("style"), "Admin.WeekdayOn.TButton")
        self.assertEqual(form.weekday_boxes[3].cget("style"), "Admin.WeekdayOff.TButton")
        self.assertEqual(form.calculated["weekly_contract_seconds"].cget("text"), "19시간 30분")
        form.condition_values["break_end_minute"].set("18:00")
        self.root.update()
        self.assertEqual(form.calculated["weekly_contract_seconds"].cget("text"), "—")
        with patch("app.gui.pages.employment_terms.confirm_save") as confirm:
            self.assertFalse(self.panel.save())
        confirm.assert_not_called()
        self.assertEqual(self.contract_logs(), [])
        form.condition_values["break_end_minute"].set("13:30")
        self.click_save()
        term_id = self.query("SELECT term_id FROM employment_terms")[0][0]
        self.assertEqual(self.panel.table.tree.item(term_id, "values")[5], "19:30 / 3일 / 월·화·수")
        self.panel.table.tree.selection_set(term_id)
        self.assertTrue(self.panel.open_correct())
        form = self.panel.form
        self.root.update()
        self.assertEqual([v.get() for v in form.weekday_vars], [True, True, True, False, False, False, False])
        self.assertEqual(tuple(form.condition_values[key].get() for key in CLOCK_FIELDS),
                         ("10:00", "17:00", "13:00", "13:30"))
        self.integrity()

    def test_real_variable_calendar_month_navigation_and_reopen(self):
        form = self.new_form(last_day="2027-02-15")
        configure_variable(form)
        self.root.update()
        cal = form.variable_calendar
        self.assertTrue(cal.winfo_ismapped())
        self.assertFalse(form.fixed_panel.winfo_ismapped())

        def select(n):
            cells = month_cells(cal.year, cal.month)
            cell = cal.cells[cells.index(n)]
            cell.invoke()
            self.root.update()
            return cell

        def set_clocks(clocks):
            if not cal.enabled.get():
                cal.toggle.invoke()
            for variable, value in zip(cal.clock_vars, clocks):
                variable.set(value)
            self.root.update()

        self.assertEqual((cal.year, cal.month), (2027, 1))
        select(7)
        set_clocks(("18:00", "23:00", "20:00", "20:30"))
        self.assertIn("4시간 30분", cal.month_hours.cget("text"))
        self.assertIn("근무", cal.cells[month_cells(2027, 1).index(7)].cget("text"))
        cal.next.invoke()
        self.root.update()
        self.assertEqual((cal.year, cal.month), (2027, 2))
        self.assertEqual(cal.cells[month_cells(2027, 2).index(16)].cget("state"), "disabled")
        select(1)
        set_clocks(("22:00", "06:00", "01:00", "01:30"))
        self.assertIn("익일 06:00", cal.preview.cget("text"))
        self.assertIn("7시간 30분", cal.month_hours.cget("text"))
        cal.prev.invoke()
        self.root.update()
        select(7)
        self.assertEqual(tuple(v.get() for v in cal.clock_vars), ("18:00", "23:00", "20:00", "20:30"))
        cal.toggle.invoke()
        self.root.update()
        self.assertIn("0일", cal.count_label.cget("text"))
        set_clocks(("18:00", "23:30", "20:00", "20:30"))
        self.click_save()
        term_id = self.query("SELECT term_id FROM employment_terms")[0][0]
        self.assertEqual(self.query("SELECT work_date, work_start_minute, work_end_minute "
                                    "FROM employment_variable_shifts ORDER BY work_date"),
                         [("2027-01-07", 1080, 1410), ("2027-02-01", 1320, 1800)])
        self.panel.table.tree.selection_set(term_id)
        self.assertTrue(self.panel.open_correct())
        self.root.update()
        cal = self.panel.form.variable_calendar
        self.assertEqual(set(cal.draft.days), {"2027-01-07", "2027-02-01"})
        app = self.controller.app
        self.assertTrue(app.show_page("audit"))
        self.root.update()
        audit = app.pages["audit"]
        audit.category.set("근로계약 관리")
        audit.search_button.invoke()
        self.root.update()
        audit_id = self.query("SELECT audit_id FROM audit_logs WHERE target_table='employment_terms'")[0][0]
        self.assertEqual(audit.table.tree.get_children(), (audit_id,))
        self.assertEqual(audit.table.tree.item(audit_id, "tags"), ("success",))
        audit.table.tree.selection_set(audit_id)
        self.root.update()
        details = audit.detail_text.get("1.0", "end")
        self.assertIn("2027-01-07 18:00~23:30", details)
        self.assertIn("2027-02-01 22:00~익일 06:00", details)
        self.assertIn("근로계약 신규 등록", details)
        self.integrity()


if __name__ == "__main__":
    unittest.main()
