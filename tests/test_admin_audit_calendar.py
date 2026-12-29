"""Date picker behavior and audit query guard; clock frozen in date-specific tests."""
from datetime import date, datetime
import unittest
from unittest.mock import patch

try:
    import tkinter as tk
except ImportError:
    tk = None

from app.gui.components.date_picker import (
    MIN_DATE, MAX_DATE, allowed_month, calendar_days, initial_month, parse_selection, shift_month,
)
from app.infrastructure.system_clock import KST, today_kst
from app.services.admin_audit_query import AuditQuery, AuditQueryError

TODAY = date(2026, 12, 29)


class CalendarModelTests(unittest.TestCase):
    def test_future_days_grey_disabled_by_model(self):
        days = {cell.day: cell for cell in calendar_days(TODAY, MIN_DATE, TODAY)}
        for day in (date(2026, 12, 1), date(2026, 12, 28), TODAY):
            self.assertTrue(days[day].selectable)
        for day in (date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)):
            self.assertFalse(days[day].selectable)
        self.assertTrue(days[date(2026, 12, 30)].in_month)
        self.assertFalse(days[date(2027, 1, 1)].in_month)
        self.assertEqual(len(days), 42)

    def test_sunday_first_and_adjacent_month(self):
        cells = calendar_days(TODAY, MIN_DATE, TODAY)
        self.assertEqual(cells[0].day, date(2026, 11, 29))
        self.assertEqual(cells[0].day.weekday(), 6)
        self.assertFalse(cells[0].selectable)
        self.assertEqual(cells[1].day, date(2026, 11, 30))
        self.assertFalse(cells[1].selectable)

    def test_past_month_and_leap_year(self):
        days = {cell.day: cell for cell in calendar_days(date(2024, 2, 1), MIN_DATE, TODAY)}
        self.assertTrue(days[date(2024, 2, 29)].selectable)
        self.assertFalse(days[date(2024, 3, 1)].selectable)
        non_leap = {cell.day for cell in calendar_days(date(2023, 2, 1), MIN_DATE, TODAY)
                    if cell.in_month}
        self.assertEqual(len(non_leap), 28)

    def test_month_year_navigation_and_date_limits(self):
        dec = date(2026, 12, 1)
        self.assertEqual(shift_month(dec, 1), date(2027, 1, 1))
        self.assertEqual(shift_month(date(2026, 1, 1), -1), date(2025, 12, 1))
        self.assertEqual(shift_month(dec, -12), date(2025, 12, 1))
        self.assertTrue(allowed_month(shift_month(dec, -1), MIN_DATE, TODAY))
        self.assertFalse(allowed_month(shift_month(dec, 1), MIN_DATE, TODAY))
        self.assertFalse(allowed_month(shift_month(dec, 12), MIN_DATE, TODAY))
        self.assertIsNone(shift_month(MIN_DATE, -1))
        self.assertIsNone(shift_month(MAX_DATE, 1))
        self.assertFalse(allowed_month(None, MIN_DATE, TODAY))

    def test_selection_and_opening_month(self):
        existing = date(2023, 5, 19)
        self.assertEqual(parse_selection(existing.isoformat(), MIN_DATE, TODAY), existing)
        self.assertEqual(initial_month(existing, TODAY, MIN_DATE, TODAY), date(2023, 5, 1))
        for value in ("", "20261229", "bad", "2026-02-30", "2027-01-01", "1969-12-31"):
            self.assertIsNone(parse_selection(value, MIN_DATE, TODAY))
        self.assertEqual(initial_month(None, TODAY, MIN_DATE, TODAY), date(2026, 12, 1))
        self.assertEqual(initial_month(date(2027, 1, 1), TODAY, MIN_DATE, TODAY), date(2026, 12, 1))

    def test_custom_range_and_clock_backwards(self):
        earliest = date(2026, 12, 20)
        cells = {cell.day: cell for cell in calendar_days(TODAY, earliest, date(2026, 12, 25))}
        self.assertFalse(cells[date(2026, 12, 19)].selectable)
        self.assertTrue(cells[earliest].selectable)
        self.assertTrue(cells[date(2026, 12, 25)].selectable)
        self.assertFalse(cells[TODAY].selectable)
        self.assertFalse(allowed_month(date(2026, 12, 1), earliest, date(2026, 12, 19)))

    def test_kst_date_at_utc_boundary(self):
        with patch("app.infrastructure.system_clock.datetime") as clock:
            # 2026-12-28 15:00 UTC is 2026-12-29 00:00 KST.
            clock.now.return_value = datetime(2026, 12, 29, tzinfo=KST)
            self.assertEqual(today_kst(), TODAY)
            clock.now.assert_called_once_with(KST)


@patch("app.services.admin_audit_query.today_kst", return_value=TODAY)
class AuditDateFilterTests(unittest.TestCase):
    def test_future_start_or_end_rejected(self, _today):
        for kwargs in ({"start":"2026-12-30"}, {"end":"2027-01-01"},
                       {"start":"2026-12-29","end":"2026-12-31"}):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(AuditQueryError, "오늘 이후"):
                AuditQuery(**kwargs).filters()

    def test_today_is_inclusive_at_kst_midnight(self, _today):
        result = AuditQuery(start="2026-12-29", end="2026-12-29").filters()
        self.assertEqual(result["start_at"], int(datetime(2026, 12, 29, tzinfo=KST).timestamp()))
        # The exclusive end timestamp can be tomorrow 00:00: the selected
        # end date is still today, and all of today's logs are included.
        self.assertEqual(result["end_at"], int(datetime(2026, 12, 30, tzinfo=KST).timestamp()))

    def test_blank_start_end_and_reverse_range(self, _today):
        result = AuditQuery().filters()
        self.assertIsNone(result["start_at"])
        self.assertIsNone(result["end_at"])
        with self.assertRaisesRegex(AuditQueryError, "시작일"):
            AuditQuery(start="2026-12-29", end="2026-12-28").filters()

    def test_future_changes_to_allowed_on_next_day(self, mocked_today):
        query = AuditQuery(end="2026-12-30")
        with self.assertRaises(AuditQueryError):
            query.filters()
        mocked_today.return_value = date(2026, 12, 30)
        self.assertIsNotNone(query.filters()["end_at"])


@unittest.skipIf(tk is None, "Tkinter unavailable")
class CalendarRealGuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No graphical display")
        self.addCleanup(self.root.destroy)
        from app.gui.theme import Theme
        from app.gui.components.date_picker import DatePicker
        self.today = TODAY
        self.value = tk.StringVar(self.root, "")
        self.picker = DatePicker(self.root, Theme(self.root), self.value,
                                 today=lambda: self.today, max_date=lambda: self.today)
        self.picker.pack(padx=10, pady=10)
        self.root.update()

    def test_open_click_future_disabled_and_today_selected(self):
        self.picker.field.event_generate("<Button-1>", x=4, y=4)
        self.root.update()
        popup = self.picker.popup
        self.assertIsNotNone(popup)
        self.assertTrue(self.picker.field.instate(["readonly"]))
        for day in (date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)):
            widget = popup.day_buttons[day]
            self.assertEqual(str(widget.cget("state")), "disabled")
            widget.invoke()
            self.assertEqual(self.value.get(), "")
        self.assertEqual(str(popup.nav_buttons[1].cget("state")), "disabled")
        self.assertFalse(popup.choose(date(2027, 1, 1)))
        popup.day_buttons[TODAY].invoke()
        self.root.update()
        self.assertEqual(self.value.get(), TODAY.isoformat())
        self.assertIsNone(self.picker.popup)
        self.assertIsNone(self.root.grab_current())

    def test_previous_month_existing_value_clear_and_close(self):
        popup = self.picker.open()
        self.assertTrue(popup.navigate(-1))
        selected = date(2026, 11, 30)
        popup.day_buttons[selected].invoke()
        self.assertEqual(self.value.get(), selected.isoformat())
        popup = self.picker.open()
        self.assertEqual(popup.month, date(2026, 11, 1))
        popup.clear_button.invoke()
        self.assertEqual(self.value.get(), "")
        self.assertIsNone(self.picker.popup)
        popup = self.picker.open()
        popup.destroy()
        self.assertIsNone(self.picker.popup)
        self.assertIsNone(self.root.grab_current())

    def test_clock_rollover_and_backward_correction(self):
        popup = self.picker.open()
        self.today = date(2026, 12, 30)
        popup._refresh_limits()
        self.assertEqual(str(popup.day_buttons[self.today].cget("state")), "normal")
        self.today = TODAY
        self.assertFalse(popup.choose(date(2026, 12, 30)))
        self.assertEqual(str(popup.day_buttons[date(2026, 12, 30)].cget("state")), "disabled")
        self.assertEqual(self.value.get(), "")
        self.today = date(2027, 1, 1)
        popup._refresh_limits()
        self.assertTrue(popup.navigate(1))
        self.assertEqual(popup.month, date(2027, 1, 1))
        popup.today_button.invoke()
        self.assertEqual(self.value.get(), "2027-01-01")

    def test_destroy_owner_cancels_popup_and_grab(self):
        popup = self.picker.open()
        self.picker.destroy()
        self.root.update()
        self.assertFalse(popup.winfo_exists())
        self.assertIsNone(popup._job)
        self.assertIsNone(self.root.grab_current())


if __name__ == "__main__":
    unittest.main()
