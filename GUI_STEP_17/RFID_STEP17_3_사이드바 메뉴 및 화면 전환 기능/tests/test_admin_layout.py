"""STEP 17.2: headless sizing/entry contracts plus real Tk layout checks."""
from contextlib import redirect_stderr
import importlib.util
import io
import sys
import types
import unittest
from unittest.mock import Mock, patch

from admin_gui import main
from app.gui.layout_metrics import choose_window_bounds
from app.gui.navigation import PAGES, PAGE_KEYS


class GeometryPolicyTests(unittest.TestCase):
    def test_default_normal_desktop(self):
        bounds = choose_window_bounds(1920, 1080)
        self.assertEqual((bounds.width, bounds.height), (1180, 700))
        self.assertEqual((bounds.min_width, bounds.min_height), (920, 600))

    def test_laptop_height_reserves_chrome(self):
        bounds = choose_window_bounds(1366, 768)
        self.assertEqual(bounds.width, 1180)
        self.assertLessEqual(bounds.height, 672)

    def test_requested_font_metrics_raise_minimum(self):
        bounds = choose_window_bounds(1920, 1080, requested_width=1300, requested_height=740)
        self.assertEqual((bounds.min_width, bounds.min_height), (1300, 740))
        self.assertGreaterEqual(bounds.width, 1300)
        self.assertGreaterEqual(bounds.height, 740)

    def test_large_request_is_capped_on_small_screen(self):
        bounds = choose_window_bounds(1024, 600, requested_width=2400, requested_height=1800)
        self.assertLessEqual(bounds.width, 976)
        self.assertLessEqual(bounds.height, 504)
        self.assertEqual(bounds.width, bounds.min_width)
        self.assertEqual(bounds.height, bounds.min_height)

    def test_very_small_screen_policy_stays_valid(self):
        for width, height in ((640, 480), (320, 240), (48, 96), (1, 1)):
            with self.subTest(screen=(width, height)):
                bounds = choose_window_bounds(width, height)
                self.assertGreaterEqual(bounds.width, 1)
                self.assertGreaterEqual(bounds.height, 1)
                self.assertLessEqual(bounds.x + bounds.width, width)
                self.assertLessEqual(bounds.y + bounds.height, height)
                self.assertLessEqual(bounds.min_width, bounds.width)
                self.assertLessEqual(bounds.min_height, bounds.height)

    def test_geometry_center_format(self):
        bounds = choose_window_bounds(1920, 1080)
        self.assertEqual(bounds.geometry, f"{bounds.width}x{bounds.height}+{bounds.x}+{bounds.y}")
        self.assertGreater(bounds.x, 0)
        self.assertGreater(bounds.y, 0)


class LayoutEntryTests(unittest.TestCase):
    def test_preview_layout_rejects_db_options(self):
        for tail in (["--db", "real.db"], ["--config", "cli_config.json"],
                     ["--branch-code", "BR"], ["--page", "employees"],
                     ["--preview"], ["--list-pages"]):
            with self.subTest(tail=tail), redirect_stderr(io.StringIO()), \
                 patch("app.gui.bootstrap.AdminContext.create") as create, \
                 self.assertRaises(SystemExit) as caught:
                main(["--preview-layout", *tail])
            self.assertEqual(caught.exception.code, 2)
            create.assert_not_called()

    def test_preview_layout_never_constructs_context_or_authentication(self):
        root = Mock()
        root.winfo_exists.return_value = True
        tk = types.SimpleNamespace(Tk=Mock(return_value=root),
                                   TclError=type("TclError", (Exception,), {}))
        preview = Mock()
        modules = {"tkinter": tk, "app.gui.layout_preview":
                   types.SimpleNamespace(LayoutPreview=preview),
                   "app.gui.auth_controller": None, "app.gui.application": None}
        with patch.dict(sys.modules, modules), \
             patch("app.gui.bootstrap.AdminSettings.from_options") as settings, \
             patch("app.gui.bootstrap.AdminContext.create") as context:
            self.assertEqual(main(["--preview-layout"]), 0)
        settings.assert_not_called()
        context.assert_not_called()
        preview.assert_called_once_with(root)
        root.mainloop.assert_called_once()
        root.destroy.assert_called_once()


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class SidebarLogicTests(unittest.TestCase):
    def test_sidebar_width_uses_measured_font(self):
        from app.gui.components.sidebar import sidebar_menu_width
        fonts = {"nav_bold": Mock(), "brand": Mock()}
        fonts["nav_bold"].measure.side_effect = lambda title: len(title) * 45
        fonts["brand"].measure.return_value = 320
        theme = types.SimpleNamespace(fonts=fonts)
        width = sidebar_menu_width(theme, PAGES)
        self.assertEqual(width, max(220, max(len(p.title) * 45 for p in PAGES) + 68, 368))

    def test_mouse_wheel_moves_only_the_local_canvas(self):
        from app.gui.components.sidebar import Sidebar
        local = types.SimpleNamespace(canvas=Mock())
        for event, steps in ((types.SimpleNamespace(num=4), -3),
                             (types.SimpleNamespace(num=5), 3),
                             (types.SimpleNamespace(delta=120), -1),
                             (types.SimpleNamespace(delta=-240), 2)):
            with self.subTest(event=event):
                local.canvas.reset_mock()
                self.assertEqual(Sidebar._wheel(local, event), "break")
                local.canvas.yview_scroll.assert_called_once_with(steps, "units")

    def test_hidden_button_is_brought_into_view(self):
        from app.gui.components.sidebar import Sidebar
        button, menu, canvas = Mock(), Mock(), Mock()
        button.winfo_y.return_value = 360
        button.winfo_height.return_value = 40
        menu.winfo_reqheight.return_value = 420
        canvas.winfo_height.return_value = 200
        canvas.canvasy.return_value = 0
        local = types.SimpleNamespace(buttons={"system": button}, menu=menu, canvas=canvas)
        Sidebar.ensure_visible(local, "system")
        canvas.yview_moveto.assert_called_once_with(216 / 420)
        canvas.reset_mock()
        canvas.canvasy.return_value = 240
        button.winfo_y.return_value = 10
        Sidebar.ensure_visible(local, "system")
        canvas.yview_moveto.assert_called_once_with(0 / 420)


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class RealLayoutTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.tk = tk
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.addCleanup(self._close)
        from app.gui.application import AdminApplication
        self.logout = Mock()
        self.change_password = Mock()
        self.app = AdminApplication(self.root, authorize=lambda: None,
                                    on_logout=self.logout, on_change_password=self.change_password)
        self.root.update()

    def _close(self):
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass

    def rect(self, widget):
        return (widget.winfo_rootx() - self.root.winfo_rootx(),
                widget.winfo_rooty() - self.root.winfo_rooty(),
                widget.winfo_width(), widget.winfo_height())

    def assert_inside(self, widget):
        x, y, w, h = self.rect(widget)
        self.assertTrue(widget.winfo_ismapped())
        self.assertGreater(w, 1)
        self.assertGreater(h, 1)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + w, self.root.winfo_width())
        self.assertLessEqual(y + h, self.root.winfo_height())

    def test_regions_have_expected_geometry(self):
        layout = self.app.layout
        for widget in (layout.header, layout.sidebar, layout.workspace,
                       layout.content, layout.status_bar):
            self.assert_inside(widget)
        hx, hy, hw, hh = self.rect(layout.header)
        sx, sy, sw, sh = self.rect(layout.sidebar)
        wx, wy, ww, wh = self.rect(layout.workspace)
        fx, fy, fw, fh = self.rect(layout.status_bar)
        self.assertEqual((hx, hy, hw), (0, 0, self.root.winfo_width()))
        self.assertEqual((fx, fw), (0, self.root.winfo_width()))
        self.assertEqual(sy, hy + hh)
        self.assertEqual(wy, sy)
        self.assertEqual(wx, sx + sw)
        self.assertEqual(wy + wh, fy)
        self.assertEqual(sy + sh, fy)
        self.assertEqual(fy + fh, self.root.winfo_height())

    def test_shell_remains_mapped_at_minimum_size(self):
        width, height = self.root.minsize()
        self.root.geometry(f"{width}x{height}+0+0")
        self.root.update()
        for widget in (self.app.header, self.app.sidebar, self.app.content, self.app.status_bar,
                       self.app.password_button, self.app.logout_button):
            self.assert_inside(widget)

    def test_content_expands_without_recreating_regions(self):
        min_w, min_h = self.root.minsize()
        max_w = max(min_w, self.root.winfo_screenwidth() - 60)
        max_h = max(min_h, self.root.winfo_screenheight() - 108)
        self.root.geometry(f"{min_w}x{min_h}+0+0")
        self.root.update()
        first_content = self.app.content
        first_width = first_content.winfo_width()
        first_height = first_content.winfo_height()
        sidebar_width = self.app.sidebar.winfo_width()
        target_w = min(max_w, min_w + 160)
        target_h = min(max_h, min_h + 100)
        self.root.geometry(f"{target_w}x{target_h}+0+0")
        self.root.update()
        self.assertIs(self.app.content, first_content)
        self.assertEqual(self.app.sidebar.winfo_width(), sidebar_width)
        self.assertGreaterEqual(first_content.winfo_width(), first_width)
        self.assertGreaterEqual(first_content.winfo_height(), first_height)
        if target_w > min_w:
            self.assertGreater(first_content.winfo_width(), first_width)
        if target_h > min_h:
            self.assertGreater(first_content.winfo_height(), first_height)

    def test_page_switch_retains_shared_layout_and_buttons(self):
        layout = self.app.layout
        header, sidebar, status = layout.header, layout.sidebar, layout.status_bar
        for spec in PAGES:
            self.app.nav_buttons[spec.key].invoke()
            self.root.update()
            self.assertIs(self.app.layout, layout)
            self.assertIs(self.app.header, header)
            self.assertIs(self.app.sidebar, sidebar)
            self.assertIs(self.app.status_bar, status)
            self.assertEqual(header.title_label.cget("text"), spec.title)
            self.assertEqual(header.description_label.cget("text"), spec.description)
            self.assertEqual(sidebar.buttons[spec.key].cget("style"), "Admin.Selected.TButton")
        self.assertEqual(tuple(sidebar.buttons), PAGE_KEYS)

    def test_header_actions_call_existing_handlers(self):
        self.app.password_button.invoke()
        self.change_password.assert_called_once_with()
        self.app.logout_button.invoke()
        self.logout.assert_called_once_with()

    def test_footer_reports_auth_but_no_fake_work_db_status(self):
        footer = self.app.status_bar
        self.assertEqual(footer.state_label.cget("text"), "관리자 인증 완료")
        self.assertIn("미연동", footer.detail_label.cget("text"))
        footer.set_status("테스트 상태", "테스트 상세")
        self.assertEqual(footer.state_label.cget("text"), "테스트 상태")
        self.assertEqual(footer.detail_label.cget("text"), "테스트 상세")

    def test_sidebar_scrolls_when_height_is_reduced(self):
        # Explicitly override the ordinary size guard to exercise scrolling
        # even on a display tall enough to show all menu entries.
        self.root.minsize(500, 250)
        self.root.geometry("920x320+0+0")
        self.root.update()
        sidebar = self.app.sidebar
        start, end = sidebar.canvas.yview()
        self.assertLess(end, 1)
        sidebar.select("system", focus=False)
        self.root.update()
        new_start, _ = sidebar.canvas.yview()
        self.assertGreater(new_start, start)
        button = sidebar.buttons["system"]
        self.assertGreaterEqual(button.winfo_rooty(),
                                sidebar.canvas.winfo_rooty() - 16)
        self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                             sidebar.canvas.winfo_rooty() + sidebar.canvas.winfo_height() + 16)


@unittest.skipIf(importlib.util.find_spec("tkinter") is None, "Tkinter not installed")
class RealLayoutPreviewTests(unittest.TestCase):
    def test_safe_preview_shares_shell_but_no_business_views(self):
        import tkinter as tk
        from app.gui.layout_preview import LayoutPreview
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("No graphical display: " + str(exc))
        self.addCleanup(root.destroy)
        with patch("sqlite3.connect", side_effect=AssertionError("unexpected DB access")), \
             patch("app.gui.page_registry.build_page_factories",
                   side_effect=AssertionError("unexpected business page factory")):
            preview = LayoutPreview(root)
            root.update()
            for spec in PAGES:
                preview.layout.sidebar.buttons[spec.key].invoke()
                root.update()
                self.assertEqual(preview.navigation.current.key, spec.key)
                self.assertEqual(preview.layout.header.title_label.cget("text"), spec.title)
            first = preview.navigator.pages["home"]
            preview.show_page("home")
            root.update()
            self.assertIs(preview.navigator.pages["home"], first)
            self.assertFalse(preview.show_page("home"))
            self.assertEqual(len(preview.navigator.pages), len(PAGE_KEYS))
            self.assertIn("미리보기", preview.layout.status_bar.state_label.cget("text"))
            self.assertEqual(tuple(preview.layout.header.buttons), ("close",))
            self.assertIn("DB 미접속", preview.layout.status_bar.detail_label.cget("text"))


if __name__ == "__main__":
    unittest.main()
