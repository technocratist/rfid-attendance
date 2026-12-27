"""Real Tk widget tests. Skipped if this process cannot open a graphical display."""
import os
import sys
import unittest
from unittest.mock import Mock, patch

try:
    import tkinter as tk
except ImportError:
    tk = None

from app.gui.navigation import PAGES


@unittest.skipIf(tk is None, "Tkinter not installed")
@unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"),
                 "No graphical DISPLAY available")
class AdminGuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("Cannot open Tk display: " + str(exc))
        self.addCleanup(self._close)
        from app.gui.application import AdminApplication
        self.app = AdminApplication(self.root, authorize=lambda: None, on_logout=Mock(), on_change_password=Mock())
        self.root.update()

    def _close(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def assert_page(self, key):
        self.root.update()
        self.assertEqual(self.app.active_key, key)
        self.assertEqual(self.app.navigation.current.key, key)
        spec = self.app.navigation.resolve(key)
        self.assertEqual(self.app.title_label.cget("text"), spec.title)
        self.assertEqual(self.app.description_label.cget("text"), spec.description)
        for other, button in self.app.nav_buttons.items():
            expected = "Admin.Selected.TButton" if other == key else "Admin.Nav.TButton"
            self.assertEqual(button.cget("style"), expected)
        for other, page in self.app.pages.items():
            self.assertEqual(bool(page.winfo_ismapped()), other == key)

    def test_starts_home(self):
        self.assert_page("home")
        self.assertEqual(list(self.app.pages), ["home"])

    def test_every_sidebar_button(self):
        for spec in PAGES:
            self.app.nav_buttons[spec.key].invoke()
            self.assert_page(spec.key)

    def test_home_shortcuts(self):
        home = self.app.pages["home"]
        for key, button in home.shortcuts.items():
            self.app.show_page("home")
            button.invoke()
            self.assert_page(key)

    def test_placeholder_home_button(self):
        self.app.show_page("cards")
        self.app.pages["cards"].home_button.invoke()
        self.assert_page("home")

    def test_lazy_and_cached_pages(self):
        self.assertNotIn("employees", self.app.pages)
        self.app.show_page("employees")
        old = self.app.pages["employees"]
        self.app.show_page("attendance")
        self.app.show_page("employees")
        self.assertIs(self.app.pages["employees"], old)
        self.assert_page("employees")

    def test_same_page_noop(self):
        home = self.app.pages["home"]
        self.assertFalse(self.app.show_page("home"))
        self.assertIs(self.app.pages["home"], home)
        self.assert_page("home")

    def test_unknown_page_keeps_visible_frame(self):
        with self.assertRaises(KeyError):
            self.app.show_page("missing")
        self.assert_page("home")

    def test_show_hide_hooks(self):
        self.app.show_page("employees")
        employee = self.app.pages["employees"]
        employee.on_hide = Mock()
        employee.on_show = Mock()
        self.app.show_page("home")
        employee.on_hide.assert_called_once_with()
        self.app.show_page("employees")
        employee.on_show.assert_called_once_with()

    def test_navigating_never_connects_database(self):
        with patch("sqlite3.connect") as connect:
            for spec in PAGES:
                self.app.show_page(spec.key)
                self.root.update()
            connect.assert_not_called()

    def test_alternate_initial_page(self):
        from app.gui.application import AdminApplication
        self.root.destroy()
        self.root = tk.Tk()
        self.app = AdminApplication(self.root, authorize=lambda: None, on_logout=Mock(), on_change_password=Mock(), initial="audit")
        self.assert_page("audit")
        self.assertEqual(list(self.app.pages), ["audit"])

    def test_custom_page_factory(self):
        from app.gui.application import AdminApplication
        from app.gui.pages.base import BasePage
        class EmployeePage(BasePage):
            def __init__(self, parent, theme, spec, navigate):
                super().__init__(parent, theme, spec, navigate)
                tk.Label(self, text="Test page").pack()
            def on_show(self):
                self.did_show = True
        self.root.destroy()
        self.root = tk.Tk()
        self.app = AdminApplication(self.root, authorize=lambda: None, on_logout=Mock(), on_change_password=Mock(), factories={"employees": EmployeePage})
        self.root.update()
        self.app.nav_buttons["employees"].invoke()
        self.assert_page("employees")
        self.assertIsInstance(self.app.pages["employees"], EmployeePage)
        self.assertTrue(self.app.pages["employees"].did_show)

    def test_minimum_size_content_inside_window(self):
        width, height = self.root.minsize()
        self.root.geometry(f"{width}x{height}+0+0")
        self.root.update()
        for key in ("home", "system", "attendance"):
            self.app.show_page(key)
            self.root.update()
            active = self.app.pages[key]
            self.assertGreater(active.winfo_width(), 300)
            self.assertGreater(active.winfo_height(), 190)
            # Ten menu entries may require vertical scrolling. Verify each
            # can be made visible inside the sidebar without changing routes.
            canvas = self.app.sidebar.canvas
            for route, button in self.app.nav_buttons.items():
                self.app.sidebar.ensure_visible(route)
                self.root.update()
                self.assertTrue(button.winfo_ismapped())
                self.assertGreaterEqual(button.winfo_rooty(), canvas.winfo_rooty())
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                     canvas.winfo_rooty() + canvas.winfo_height())
            self.app.sidebar.ensure_visible(key)
            self.root.update()
            widgets = list(active.shortcuts.values()) if key == "home" else [active.home_button]
            for widget in widgets:
                self.assertTrue(widget.winfo_ismapped())
                x = widget.winfo_rootx()-self.root.winfo_rootx()
                y = widget.winfo_rooty()-self.root.winfo_rooty()
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(x+widget.winfo_width(), self.root.winfo_width())
                self.assertLessEqual(y+widget.winfo_height(), self.root.winfo_height())

    def test_on_show_failure_restores_menu_content_and_status(self):
        from app.gui.pages.base import BasePage
        class FailingPage(BasePage):
            def on_show(self):
                raise RuntimeError("private detail")
        self.app._factories["employees"] = FailingPage
        self.assertFalse(self.app.show_page("employees"))
        self.assert_page("home")
        self.assertNotIn("employees", self.app.pages)
        self.assertIn("화면 전환 실패", self.app.status_bar.detail_label.cget("text"))
        self.assertNotIn("private", self.app.status_bar.detail_label.cget("text"))
        self.assertTrue(self.app.show_page("cards"))
        self.assert_page("cards")
        self.assertIn("미연동", self.app.status_bar.detail_label.cget("text"))

    def test_partial_factory_failure_removes_orphan_widgets(self):
        prior = set(self.app.content.winfo_children())
        def broken(parent, theme, spec, navigate):
            tk.Frame(parent)
            raise RuntimeError("constructor error")
        self.app._factories["employees"] = broken
        self.assertFalse(self.app.show_page("employees"))
        self.assertEqual(set(self.app.content.winfo_children()), prior)
        self.assert_page("home")

    def test_destroy_calls_lifecycle_for_all_cached_pages(self):
        self.app.show_page("employees")
        pages = list(self.app.pages.values())
        for page in pages:
            page.on_hide = Mock()
            page.on_close = Mock()
        self.app.destroy()
        pages[0].on_hide.assert_not_called()
        pages[1].on_hide.assert_called_once_with()
        for page in pages:
            page.on_close.assert_called_once_with()
            self.assertFalse(page.winfo_exists())
        self.assertFalse(self.app.pages)

    def test_recovery_failure_requests_logout_and_releases_views(self):
        self.app.show_page("employees")
        self.app.pages["employees"].on_show = Mock(side_effect=RuntimeError("rollback"))
        from app.gui.pages.base import BasePage
        class FailingPage(BasePage):
            def on_show(self):
                raise RuntimeError("target")
        self.app._factories["cards"] = FailingPage
        self.assertFalse(self.app.show_page("cards"))
        self.app.on_logout.assert_called_once()
        self.assertIn("화면 복구 실패", self.app.on_logout.call_args.args[0])
        self.assertFalse(self.app.pages)


if __name__ == "__main__":
    unittest.main()
